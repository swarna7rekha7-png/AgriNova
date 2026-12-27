
from pathlib import Path
from fastapi import FastAPI, HTTPException, Query, Depends, Response, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, EmailStr
from typing import List, Optional, Literal
from datetime import date, datetime, timedelta, timezone
from contextlib import contextmanager
import sqlite3
import os
import csv
import secrets
import hashlib
import hmac
import math
import re

# Supplementary AGMARKNET-republished mandi observations
from backend.mandi_live import (
    get_live_mandi_records,
    get_feed_status,
)


# =========================================================
# CONFIGURATION
# =========================================================

app = FastAPI(
    title="AgriNova API",
    description="Agricultural Financial Intelligence Platform",
    version="4.1.0"
)

FRONTEND_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "FRONTEND_ORIGINS",
        "http://localhost:5500,http://127.0.0.1:5500"
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(
    os.getenv(
        "AGRINOVA_DB_PATH",
        str(BASE_DIR / "agrinova.db")
    )
)
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
MANDI_CSV_PATH = BASE_DIR / "data" / "mandi_prices.csv"

SESSION_COOKIE = "agrinova_session"
SESSION_DAYS = 7
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"


# =========================================================
# DATABASE HELPERS
# =========================================================

@contextmanager
def get_connection():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def table_columns(conn, table):
    return {
        row["name"]
        for row in conn.execute(
            f"PRAGMA table_info({table})"
        ).fetchall()
    }


def init_db():
    with get_connection() as conn:

        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS plans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                crop TEXT NOT NULL,
                expected_income REAL NOT NULL,
                expected_expenses REAL NOT NULL,
                available_savings REAL NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS seasonal_plans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                crop TEXT NOT NULL,
                starting_balance REAL NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS monthly_cashflow (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plan_id INTEGER NOT NULL,
                month TEXT NOT NULL,
                expected_income REAL NOT NULL,
                expected_expenses REAL NOT NULL,
                FOREIGN KEY(plan_id) REFERENCES seasonal_plans(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                transaction_type TEXT NOT NULL
                    CHECK(transaction_type IN ('income', 'expense')),
                category TEXT NOT NULL,
                description TEXT DEFAULT '',
                amount REAL NOT NULL CHECK(amount > 0),
                transaction_date TEXT NOT NULL,
                crop_business TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)

        # Safe migration: existing records are preserved.
        for table in ("plans", "seasonal_plans", "transactions"):
            columns = table_columns(conn, table)
            if "user_id" not in columns:
                conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN user_id INTEGER REFERENCES users(id)"
                )

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_plans_user
            ON plans(user_id, id DESC)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_seasonal_user
            ON seasonal_plans(user_id, id DESC)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_transactions_user_date
            ON transactions(user_id, transaction_date)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_sessions_token
            ON sessions(token_hash)
        """)


init_db()


# =========================================================
# PASSWORD AND SESSION SECURITY
# =========================================================

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1
    )
    return "scrypt$" + salt.hex() + "$" + derived.hex()


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, salt_hex, hash_hex = stored.split("$")
        if algorithm != "scrypt":
            return False

        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)

        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=2**14,
            r=8,
            p=1
        )

        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def hash_session(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(response: Response, user_id: int):
    token = secrets.token_urlsafe(48)
    now = datetime.now(timezone.utc)
    expiry = now + timedelta(days=SESSION_DAYS)

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO sessions (
                user_id, token_hash, expires_at, created_at
            )
            VALUES (?, ?, ?, ?)
        """, (
            user_id,
            hash_session(token),
            expiry.isoformat(),
            now.isoformat()
        ))

    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        max_age=SESSION_DAYS * 24 * 60 * 60,
        path="/"
    )


def get_current_user(request: Request):
    token = request.cookies.get(SESSION_COOKIE)

    if not token:
        raise HTTPException(
            status_code=401,
            detail="Please login to access your account."
        )

    with get_connection() as conn:
        row = conn.execute("""
            SELECT users.id, users.name, users.email
            FROM sessions
            JOIN users ON users.id = sessions.user_id
            WHERE sessions.token_hash = ?
              AND sessions.expires_at > ?
        """, (
            hash_session(token),
            datetime.now(timezone.utc).isoformat()
        )).fetchone()

    if not row:
        raise HTTPException(
            status_code=401,
            detail="Your session has expired. Please login again."
        )

    return dict(row)


# =========================================================
# INPUT MODELS
# =========================================================

class RegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class FinancialPlan(BaseModel):
    crop: str = Field(min_length=1, max_length=100)
    expected_income: float = Field(ge=0, le=1_000_000_000_000)
    expected_expenses: float = Field(ge=0, le=1_000_000_000_000)
    available_savings: float = Field(ge=0, le=1_000_000_000_000)


class MonthlyEntry(BaseModel):
    month: str = Field(min_length=1, max_length=50)
    expected_income: float = Field(ge=0, le=1_000_000_000_000)
    expected_expenses: float = Field(ge=0, le=1_000_000_000_000)


class SeasonalPlan(BaseModel):
    crop: str = Field(min_length=1, max_length=100)
    starting_balance: float = Field(ge=0, le=1_000_000_000_000)
    months: List[MonthlyEntry]


class TransactionCreate(BaseModel):
    transaction_type: Literal["income", "expense"]
    category: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    amount: float = Field(gt=0, le=1_000_000_000_000)
    transaction_date: date
    crop_business: str = Field(default="", max_length=100)


# =========================================================
# AUTHENTICATION API
# =========================================================

@app.post("/api/auth/register")
def register(data: RegisterRequest, response: Response):
    name = data.name.strip()
    email = str(data.email).strip().lower()

    if len(name) < 2:
        raise HTTPException(400, "Please enter your full name.")

    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(400, "Please enter a valid email address.")

    if len(data.password) < 8:
        raise HTTPException(400, "Password must contain at least 8 characters.")

    with get_connection() as conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE email = ?",
            (email,)
        ).fetchone()

        if existing:
            raise HTTPException(
                status_code=409,
                detail="An account with this email already exists."
            )

        cursor = conn.execute("""
            INSERT INTO users (name, email, password_hash, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            name,
            email,
            hash_password(data.password),
            datetime.now(timezone.utc).isoformat()
        ))

        user_id = cursor.lastrowid

    create_session(response, user_id)

    return {
        "success": True,
        "message": "Account created successfully.",
        "user": {
            "id": user_id,
            "name": name,
            "email": email
        }
    }


@app.post("/api/auth/login")
def login(data: LoginRequest, response: Response):
    email = str(data.email).strip().lower()

    with get_connection() as conn:
        user = conn.execute("""
            SELECT id, name, email, password_hash
            FROM users
            WHERE email = ?
        """, (email,)).fetchone()

    if not user or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(
            status_code=401,
            detail="Incorrect email or password."
        )

    create_session(response, user["id"])

    return {
        "success": True,
        "message": "Login successful.",
        "user": {
            "id": user["id"],
            "name": user["name"],
            "email": user["email"]
        }
    }


@app.get("/api/auth/me")
def get_me(user=Depends(get_current_user)):
    return {
        "authenticated": True,
        "user": user
    }


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(SESSION_COOKIE)

    if token:
        with get_connection() as conn:
            conn.execute(
                "DELETE FROM sessions WHERE token_hash = ?",
                (hash_session(token),)
            )

    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax"
    )

    return {
        "success": True,
        "message": "Logged out successfully."
    }


# =========================================================
# HOME AND HEALTH
# =========================================================

@app.get("/")
def home():
    return {
        "message": "Welcome to AgriNova!",
        "version": "4.1",
        "status": "Running"
    }


@app.get("/api/health")
def health():
    return {
        "status": "healthy",
        "database": "connected",
        "engine": "Seasonal Financial Intelligence",
        "market_data_file": MANDI_CSV_PATH.exists()
    }


# =========================================================
# FINANCIAL PLANNER
# =========================================================

@app.post("/api/plan")
def create_plan(plan: FinancialPlan, user=Depends(get_current_user)):
    crop = plan.crop.strip()

    if not crop:
        raise HTTPException(400, "Please enter a crop or business name.")

    balance = (
        plan.expected_income
        + plan.available_savings
        - plan.expected_expenses
    )

    if balance < 0:
        status = "Potential funding gap"
        advice = (
            "Your projected expenses exceed your expected income "
            "and savings. Review essential expenses and compare "
            "available support options carefully."
        )
    elif balance < plan.expected_income * 0.15:
        status = "Limited financial buffer"
        advice = (
            "Your projected balance is positive but limited. "
            "Consider keeping a reserve for unexpected costs."
        )
    else:
        status = "Positive projected balance"
        advice = (
            "Your current estimate shows a positive balance. "
            "Reserve funds for future seasonal expenses."
        )

    with get_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO plans (
                user_id, crop, expected_income, expected_expenses,
                available_savings, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            user["id"],
            crop,
            plan.expected_income,
            plan.expected_expenses,
            plan.available_savings,
            date.today().isoformat()
        ))
        plan_id = cursor.lastrowid

    return {
        "plan_id": plan_id,
        "crop": crop,
        "expected_income": plan.expected_income,
        "expected_expenses": plan.expected_expenses,
        "available_savings": plan.available_savings,
        "projected_balance": round(balance, 2),
        "status": status,
        "advice": advice,
        "note": "Estimates are based on the figures entered. They do not establish loan or scheme eligibility."
    }


@app.get("/api/plans")
def get_plans(user=Depends(get_current_user)):
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT id, crop, expected_income, expected_expenses,
                   available_savings, created_at
            FROM plans
            WHERE user_id = ?
            ORDER BY id DESC
        """, (user["id"],)).fetchall()

    return [dict(row) for row in rows]


# =========================================================
# SEASONAL FINANCIAL FORECAST
# =========================================================

@app.post("/api/seasonal-plan")
def create_seasonal_plan(
    plan: SeasonalPlan,
    user=Depends(get_current_user)
):
    crop = plan.crop.strip()

    if not crop:
        raise HTTPException(400, "Please enter a crop or business name.")

    if not plan.months:
        raise HTTPException(400, "Please add at least one monthly entry.")

    if len(plan.months) > 12:
        raise HTTPException(400, "A seasonal plan can contain at most 12 months.")

    month_names = [entry.month.strip() for entry in plan.months]

    if any(not month for month in month_names):
        raise HTTPException(400, "Every entry must have a month.")

    if len(set(m.casefold() for m in month_names)) != len(month_names):
        raise HTTPException(400, "Duplicate months are not allowed.")

    current_balance = plan.starting_balance
    monthly_results = []
    shortage_months = []
    total_income = 0
    total_expenses = 0

    for entry in plan.months:
        total_income += entry.expected_income
        total_expenses += entry.expected_expenses

        opening_balance = current_balance
        current_balance += entry.expected_income - entry.expected_expenses

        month_status = (
            "Potential shortage" if current_balance < 0
            else "Positive balance"
        )

        if current_balance < 0:
            shortage_months.append({
                "month": entry.month,
                "shortage_amount": round(abs(current_balance), 2)
            })

        monthly_results.append({
            "month": entry.month,
            "opening_balance": round(opening_balance, 2),
            "expected_income": entry.expected_income,
            "expected_expenses": entry.expected_expenses,
            "closing_balance": round(current_balance, 2),
            "status": month_status
        })

    if shortage_months:
        overall_status = "Potential seasonal cash-flow shortage"
        advice = (
            "Your forecast identifies one or more months where projected "
            "funds may become insufficient. Review expense timing and "
            "verified financial support options."
        )
    else:
        overall_status = "No projected negative monthly balance"
        advice = (
            "Your estimates do not show a negative monthly closing balance. "
            "Continue monitoring expenses and maintain an emergency reserve."
        )

    with get_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO seasonal_plans (
                user_id, crop, starting_balance, created_at
            )
            VALUES (?, ?, ?, ?)
        """, (
            user["id"],
            crop,
            plan.starting_balance,
            date.today().isoformat()
        ))

        plan_id = cursor.lastrowid

        for entry in plan.months:
            conn.execute("""
                INSERT INTO monthly_cashflow (
                    plan_id, month, expected_income, expected_expenses
                )
                VALUES (?, ?, ?, ?)
            """, (
                plan_id,
                entry.month.strip(),
                entry.expected_income,
                entry.expected_expenses
            ))

    return {
        "plan_id": plan_id,
        "crop": crop,
        "starting_balance": plan.starting_balance,
        "total_expected_income": round(total_income, 2),
        "total_expected_expenses": round(total_expenses, 2),
        "final_projected_balance": round(current_balance, 2),
        "overall_status": overall_status,
        "shortage_months": shortage_months,
        "monthly_forecast": monthly_results,
        "advice": advice,
        "note": "This forecast is based only on user-provided estimates."
    }


@app.get("/api/seasonal-plans")
def get_seasonal_plans(user=Depends(get_current_user)):
    with get_connection() as conn:
        plans = conn.execute("""
            SELECT * FROM seasonal_plans
            WHERE user_id = ?
            ORDER BY id DESC
        """, (user["id"],)).fetchall()

        result = []

        for plan in plans:
            entries = conn.execute("""
                SELECT month, expected_income, expected_expenses
                FROM monthly_cashflow
                WHERE plan_id = ?
                ORDER BY id ASC
            """, (plan["id"],)).fetchall()

            result.append({
                "id": plan["id"],
                "crop": plan["crop"],
                "starting_balance": plan["starting_balance"],
                "created_at": plan["created_at"],
                "months": [dict(entry) for entry in entries]
            })

    return result


# =========================================================
# ACTUAL FINANCIAL TRANSACTIONS
# =========================================================

@app.post("/api/transactions")
def create_transaction(
    transaction: TransactionCreate,
    user=Depends(get_current_user)
):
    category = transaction.category.strip()

    if not category:
        raise HTTPException(400, "Please enter a transaction category.")

    with get_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO transactions (
                user_id, transaction_type, category, description,
                amount, transaction_date, crop_business, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user["id"],
            transaction.transaction_type,
            category,
            transaction.description.strip(),
            transaction.amount,
            transaction.transaction_date.isoformat(),
            transaction.crop_business.strip(),
            datetime.now(timezone.utc).isoformat(timespec="seconds")
        ))

        transaction_id = cursor.lastrowid

    return {
        "message": "Transaction saved successfully.",
        "transaction_id": transaction_id,
        "transaction_type": transaction.transaction_type,
        "category": category,
        "amount": transaction.amount,
        "transaction_date": transaction.transaction_date.isoformat()
    }


@app.get("/api/transactions")
def get_transactions(
    transaction_type: Optional[Literal["income", "expense"]] = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user=Depends(get_current_user)
):
    query = "SELECT * FROM transactions WHERE user_id = ?"
    params = [user["id"]]

    if transaction_type:
        query += " AND transaction_type = ?"
        params.append(transaction_type)

    query += " ORDER BY transaction_date DESC, id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()

    return [dict(row) for row in rows]


@app.get("/api/transactions/summary")
def transaction_summary(user=Depends(get_current_user)):
    with get_connection() as conn:
        income = conn.execute("""
            SELECT COALESCE(SUM(amount), 0)
            FROM transactions
            WHERE user_id = ? AND transaction_type = 'income'
        """, (user["id"],)).fetchone()[0]

        expenses = conn.execute("""
            SELECT COALESCE(SUM(amount), 0)
            FROM transactions
            WHERE user_id = ? AND transaction_type = 'expense'
        """, (user["id"],)).fetchone()[0]

        count = conn.execute("""
            SELECT COUNT(*) FROM transactions WHERE user_id = ?
        """, (user["id"],)).fetchone()[0]

    return {
        "total_income": round(income, 2),
        "total_expenses": round(expenses, 2),
        "net_cash_flow": round(income - expenses, 2),
        "transaction_count": count,
        "source": "User-recorded financial transactions"
    }


# =========================================================
# MANDI DATA: CSV + SUPPLEMENTARY LIVE FEED
# =========================================================

def read_mandi_data():
    if not MANDI_CSV_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail="Mandi CSV not found. Place mandi_prices.csv inside backend/data/."
        )

    required_columns = [
        "State", "District", "Market", "Commodity", "Variety",
        "Grade", "Arrival_Date", "Min_x0020_Price",
        "Max_x0020_Price", "Modal_x0020_Price"
    ]

    records = []

    try:
        with open(
            MANDI_CSV_PATH,
            "r",
            encoding="utf-8-sig",
            newline=""
        ) as file:
            reader = csv.DictReader(file)

            missing = [
                col for col in required_columns
                if col not in (reader.fieldnames or [])
            ]

            if missing:
                raise HTTPException(
                    status_code=500,
                    detail=f"CSV is missing columns: {missing}"
                )

            for row in reader:

                def price_value(column):
                    value = row.get(column, "")
                    try:
                        number = float(value) if value else None
                        return (
                            number
                            if number is not None and math.isfinite(number)
                            else None
                        )
                    except (ValueError, TypeError):
                        return None

                records.append({
                    "state": (row.get("State") or "").strip(),
                    "district": (row.get("District") or "").strip(),
                    "market": (row.get("Market") or "").strip(),
                    "commodity": (row.get("Commodity") or "").strip(),
                    "variety": (row.get("Variety") or "").strip(),
                    "grade": (row.get("Grade") or "").strip(),
                    "arrival_date": (row.get("Arrival_Date") or "").strip(),
                    "minimum_price": price_value("Min_x0020_Price"),
                    "maximum_price": price_value("Max_x0020_Price"),
                    "modal_price": price_value("Modal_x0020_Price"),
                    "source": "Downloaded AGMARKNET dataset snapshot",
                    "source_type": "csv",
                    "source_revision": None,
                    "price_unit": "As provided in source dataset"
                })

    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Unable to read mandi CSV: {str(error)}"
        )

    return records


def normalize_market_date(value):
    value = str(value or "").strip()

    if not value:
        return ""

    # Normalize common date formats so CSV and feed records
    # can be compared consistently.
    for fmt in (
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%Y/%m/%d",
        "%d.%m.%Y"
    ):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue

    return value.casefold()


def normalize_market_key(record):
    return (
        str(record.get("state", "")).strip().casefold(),
        str(record.get("district", "")).strip().casefold(),
        str(record.get("market", "")).strip().casefold(),
        str(record.get("commodity", "")).strip().casefold(),
        str(record.get("variety", "")).strip().casefold(),
        str(record.get("grade", "")).strip().casefold(),
        normalize_market_date(record.get("arrival_date"))
    )


def read_combined_mandi_data():
    """
    Combines the downloaded CSV snapshot with checked supplementary
    feed records. Checked feed observations take precedence when the
    same market/date observation exists in both sources.
    """

    csv_records = read_mandi_data()

    try:
        live_result = get_live_mandi_records()
    except Exception as error:
        live_result = {
            "records": [],
            "errors": [str(error)],
            "feed_status": {},
            "source_note": (
                "Supplementary feed is temporarily unavailable. "
                "Downloaded CSV records are still being served."
            )
        }

    live_records = live_result.get("records", []) or []
    combined = {}

    for record in csv_records:
        combined[normalize_market_key(record)] = record

    for record in live_records:
        normalized = {
            "state": str(record.get("state", "")).strip(),
            "district": str(record.get("district", "")).strip(),
            "market": str(record.get("market", "")).strip(),
            "commodity": str(record.get("commodity", "")).strip(),
            "variety": str(record.get("variety", "")).strip(),
            "grade": str(record.get("grade", "")).strip(),
            "arrival_date": str(record.get("arrival_date", "")).strip(),
            "minimum_price": record.get("minimum_price"),
            "maximum_price": record.get("maximum_price"),
            "modal_price": record.get("modal_price"),
            "source": record.get(
                "source",
                "Open Telugu AGMARKNET-republished supplementary feed"
            ),
            "source_type": "supplementary_feed",
            "source_revision": record.get("source_revision"),
            "price_unit": record.get(
                "price_unit",
                "As reported by supplementary feed"
            )
        }

        combined[normalize_market_key(normalized)] = normalized

    records = list(combined.values())

    return records, {
        "csv_records": len(csv_records),
        "supplementary_records": len(live_records),
        "feed_status": live_result.get("feed_status", {}),
        "feed_errors": live_result.get("errors", []),
        "source_note": live_result.get(
            "source_note",
            "Supplementary observations are provided by a third-party publisher."
        )
    }


def filter_mandi_records(records, state=None, district=None,
                         market=None, commodity=None):
    filters = {
        "state": state,
        "district": district,
        "market": market,
        "commodity": commodity
    }

    for field, value in filters.items():
        if value:
            search_value = value.strip().casefold()
            records = [
                record for record in records
                if search_value in str(record.get(field, "")).casefold()
            ]

    return records


# =========================================================
# MANDI FEED STATUS
# =========================================================

@app.get("/api/market-prices/live/status")
def market_live_status():
    try:
        status = get_feed_status()
        return {
            "success": True,
            "feed": status,
            "source_explanation": (
                "The supplementary feed is published by Open Telugu and "
                "republishes AGMARKNET observations. It is not a direct "
                "Government of India API."
            ),
            "primary_dataset": "Downloaded AGMARKNET CSV snapshot",
            "supplementary_source": "Open Telugu public mandi feed"
        }
    except Exception as error:
        return {
            "success": False,
            "message": "Unable to retrieve supplementary feed status.",
            "error": str(error),
            "primary_dataset_available": MANDI_CSV_PATH.exists()
        }


# =========================================================
# MANDI FILTERS
# =========================================================

@app.get("/api/market-prices/filters")
def market_price_filters(
    state: Optional[str] = None,
    district: Optional[str] = None,
    market: Optional[str] = None,
    commodity: Optional[str] = None
):
    records, metadata = read_combined_mandi_data()

    records = filter_mandi_records(
        records,
        state=state,
        district=district,
        market=market,
        commodity=commodity
    )

    def unique_values(field):
        return sorted({
            record[field]
            for record in records
            if record.get(field)
        })

    return {
        "states": unique_values("state"),
        "districts": unique_values("district"),
        "markets": unique_values("market"),
        "commodities": unique_values("commodity"),
        "total_records": len(records),
        "sources": {
            "csv_records": metadata["csv_records"],
            "supplementary_records": metadata["supplementary_records"]
        }
    }


# =========================================================
# MANDI PRICE SEARCH
# =========================================================

@app.get("/api/market-prices")
def get_market_prices(
    state: Optional[str] = None,
    district: Optional[str] = None,
    market: Optional[str] = None,
    commodity: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0)
):
    records, metadata = read_combined_mandi_data()

    records = filter_mandi_records(
        records,
        state=state,
        district=district,
        market=market,
        commodity=commodity
    )

    records.sort(
        key=lambda item: normalize_market_date(item.get("arrival_date")),
        reverse=True
    )

    total_records = len(records)
    selected_records = records[offset:offset + limit]

    modified = None
    if MANDI_CSV_PATH.exists():
        modified = datetime.fromtimestamp(
            MANDI_CSV_PATH.stat().st_mtime
        ).isoformat(timespec="seconds")

    return {
        "source": (
            "Downloaded AGMARKNET dataset snapshot combined with "
            "Open Telugu supplementary AGMARKNET-republished observations"
        ),
        "file_name": "mandi_prices.csv",
        "file_last_modified": modified,
        "total_records": total_records,
        "returned_records": len(selected_records),
        "limit": limit,
        "offset": offset,
        "records": selected_records,
        "source_counts": {
            "csv_records": metadata["csv_records"],
            "supplementary_records": metadata["supplementary_records"]
        },
        "feed_status": metadata["feed_status"],
        "feed_errors": metadata["feed_errors"],
        "data_note": (
            "The downloaded CSV is a dataset snapshot. Supplementary "
            "observations are republished by a third-party feed provider "
            "and may be delayed. Check each record's source and arrival date. "
            "Prices are not guaranteed to be current market offers."
        )
    }


# =========================================================
# MANDI SUMMARY
# =========================================================

@app.get("/api/market-prices/summary")
def market_price_summary():
    records, metadata = read_combined_mandi_data()

    states = sorted({
        record["state"]
        for record in records
        if record["state"]
    })

    ap_records = [
        record for record in records
        if record["state"].casefold() == "andhra pradesh"
    ]

    tg_records = [
        record for record in records
        if record["state"].casefold() == "telangana"
    ]

    return {
        "total_records": len(records),
        "states_count": len(states),
        "andhra_pradesh_records": len(ap_records),
        "andhra_pradesh_markets": len({
            record["market"] for record in ap_records if record["market"]
        }),
        "andhra_pradesh_commodities": len({
            record["commodity"] for record in ap_records if record["commodity"]
        }),
        "telangana_records": len(tg_records),
        "available_states": states,
        "csv_records": metadata["csv_records"],
        "supplementary_records": metadata["supplementary_records"],
        "feed_status": metadata["feed_status"],
        "source": (
            "Downloaded AGMARKNET dataset snapshot and supplementary "
            "Open Telugu AGMARKNET-republished feed"
        )
    }


# =========================================================
# MARKET COMPARISON
# =========================================================

@app.get("/api/market-prices/comparison")
def compare_market_prices(
    commodity: str = Query(...),
    state: str = Query(default=""),
    district: str = Query(default="")
):
    records, metadata = read_combined_mandi_data()

    records = [
        record for record in records
        if record["commodity"].strip().casefold()
        == commodity.strip().casefold()
    ]

    if state:
        records = [
            record for record in records
            if record["state"].strip().casefold()
            == state.strip().casefold()
        ]

    if district:
        records = [
            record for record in records
            if record["district"].strip().casefold()
            == district.strip().casefold()
        ]

    records = [
        record for record in records
        if record["modal_price"] is not None
    ]

    if not records:
        return {
            "success": True,
            "commodity": commodity,
            "state": state,
            "district": district,
            "total_records": 0,
            "markets_count": 0,
            "highest_modal_price": None,
            "lowest_modal_price": None,
            "price_difference": None,
            "records": [],
            "source_counts": {
                "csv_records": metadata["csv_records"],
                "supplementary_records": metadata["supplementary_records"]
            },
            "message": "No matching market observations found."
        }

    highest = max(records, key=lambda item: item["modal_price"])
    lowest = min(records, key=lambda item: item["modal_price"])

    return {
        "success": True,
        "commodity": commodity,
        "state": state,
        "district": district,
        "total_records": len(records),
        "markets_count": len({
            item["market"] for item in records
        }),
        "highest_modal_price": highest,
        "lowest_modal_price": lowest,
        "price_difference": round(
            highest["modal_price"] - lowest["modal_price"], 2
        ),
        "records": records,
        "source_counts": {
            "csv_records": metadata["csv_records"],
            "supplementary_records": metadata["supplementary_records"]
        },
        "feed_status": metadata["feed_status"],
        "source": (
            "Downloaded AGMARKNET dataset snapshot and supplementary "
            "Open Telugu AGMARKNET-republished feed"
        ),
        "data_note": (
            "Comparison uses recorded modal prices from the available "
            "dataset and supplementary observations. Check source and "
            "arrival date. A higher recorded modal price does not guarantee "
            "that a farmer can sell at that price."
        )
    }


# =========================================================
# USER-SCOPED FINANCIAL ADVISORY
# =========================================================

@app.get("/api/advisory")
def financial_advisory(
    plan_id: Optional[int] = None,
    user=Depends(get_current_user)
):
    with get_connection() as conn:

        if plan_id is not None:
            plan = conn.execute("""
                SELECT * FROM plans
                WHERE id = ? AND user_id = ?
            """, (plan_id, user["id"])).fetchone()

            if not plan:
                raise HTTPException(404, "Financial plan not found.")
        else:
            plan = conn.execute("""
                SELECT * FROM plans
                WHERE user_id = ?
                ORDER BY id DESC LIMIT 1
            """, (user["id"],)).fetchone()

        income = conn.execute("""
            SELECT COALESCE(SUM(amount), 0)
            FROM transactions
            WHERE user_id = ? AND transaction_type = 'income'
        """, (user["id"],)).fetchone()[0]

        expenses = conn.execute("""
            SELECT COALESCE(SUM(amount), 0)
            FROM transactions
            WHERE user_id = ? AND transaction_type = 'expense'
        """, (user["id"],)).fetchone()[0]

        transaction_count = conn.execute("""
            SELECT COUNT(*) FROM transactions WHERE user_id = ?
        """, (user["id"],)).fetchone()[0]

        seasonal = conn.execute("""
            SELECT * FROM seasonal_plans
            WHERE user_id = ?
            ORDER BY id DESC LIMIT 1
        """, (user["id"],)).fetchone()

        shortage_months = []

        if seasonal:
            monthly = conn.execute("""
                SELECT month, expected_income, expected_expenses
                FROM monthly_cashflow
                WHERE plan_id = ?
                ORDER BY id ASC
            """, (seasonal["id"],)).fetchall()

            balance = seasonal["starting_balance"]

            for entry in monthly:
                balance += entry["expected_income"] - entry["expected_expenses"]

                if balance < 0:
                    shortage_months.append({
                        "month": entry["month"],
                        "projected_balance": round(balance, 2)
                    })

    recommendations = []

    if plan:
        expected_income = plan["expected_income"]
        expected_expenses = plan["expected_expenses"]
        savings = plan["available_savings"]
        crop_business = plan["crop"]

        projected_balance = expected_income + savings - expected_expenses

        if projected_balance < 0:
            risk_level = "High attention needed"
            recommendations.append({
                "title": "Potential funding gap",
                "priority": "High",
                "explanation": "Your projected expenses exceed your expected income and available savings.",
                "action": "Review essential expenses, payment timing and verified formal financial support options."
            })
        elif projected_balance < expected_income * 0.15:
            risk_level = "Moderate attention needed"
            recommendations.append({
                "title": "Limited financial buffer",
                "priority": "Medium",
                "explanation": "Your projected balance is positive but relatively small compared with expected income.",
                "action": "Consider maintaining a reserve for unexpected seasonal costs."
            })
        else:
            risk_level = "Positive projected position"
            recommendations.append({
                "title": "Positive projected balance",
                "priority": "Low",
                "explanation": "Your entered estimates currently show a positive projected balance.",
                "action": "Continue tracking expenses and preserve funds for future commitments."
            })
    else:
        expected_income = None
        expected_expenses = None
        savings = None
        projected_balance = None
        crop_business = None
        risk_level = "Insufficient information"

        recommendations.append({
            "title": "Create a financial plan",
            "priority": "High",
            "explanation": "No saved financial plan is available for your account.",
            "action": "Enter expected income, expenses and available savings in the financial planner."
        })

    if transaction_count > 0:
        if income - expenses < 0:
            recommendations.append({
                "title": "Recorded expenses exceed recorded income",
                "priority": "Medium",
                "explanation": "Your saved transaction records show higher expenses than income.",
                "action": "Review recent transactions and upcoming payment commitments."
            })
        else:
            recommendations.append({
                "title": "Recorded cash flow is positive",
                "priority": "Low",
                "explanation": "Your recorded income currently exceeds your recorded expenses.",
                "action": "Continue recording transactions to maintain an accurate financial picture."
            })

    if shortage_months:
        recommendations.append({
            "title": "Seasonal cash-flow warning",
            "priority": "High",
            "explanation": f"Your seasonal forecast identifies {len(shortage_months)} month(s) with negative projected balances.",
            "action": "Review the affected months and explore appropriate payment scheduling."
        })

    return {
        "success": True,
        "advisory_engine": "AgriNova Explainable Financial Advisory v2",
        "profile": {
            "crop_or_business": crop_business
        },
        "financial_summary": {
            "expected_income": expected_income,
            "expected_expenses": expected_expenses,
            "available_savings": savings,
            "projected_balance": (
                round(projected_balance, 2)
                if projected_balance is not None else None
            )
        },
        "actual_transactions": {
            "recorded_income": round(income, 2),
            "recorded_expenses": round(expenses, 2),
            "net_recorded_cash_flow": round(income - expenses, 2),
            "transaction_count": transaction_count
        },
        "seasonal_warnings": shortage_months,
        "risk_indicator": risk_level,
        "recommendations": recommendations,
        "important_note": (
            "This is an estimate-based decision-support prototype. "
            "Forecasts and recorded transactions are separate data sources. "
            "Recommendations do not guarantee financial outcomes, loan approval "
            "or scheme eligibility."
        )
    }


# =========================================================
# INSURANCE INFORMATION DIRECTORY
# =========================================================

INSURANCE_SOURCE_DATE = "2026-12-27"
CONTACT_DIRECTORY_CHECKED_ON = "2026-12-27"

AGRICULTURE_CONTACTS = {
    "kurnool": {
        "district": "Kurnool",
        "department": "Office of the Joint Director of Agriculture",
        "designation": "Joint Director of Agriculture",
        "phone": "8886614216",
        "email": "agriknl@ap.nic.in",
        "official_page": "https://kurnool.ap.gov.in/agriculture-department/"
    },
    "ysr kadapa": {
        "district": "YSR Kadapa",
        "department": "Office of the Joint Director of Agriculture",
        "designation": "Joint Director of Agriculture",
        "phone": "8886613420",
        "email": "jdakadapa99@gmail.com",
        "official_page": "https://kadapa.ap.gov.in/"
    },
    "spsr nellore": {
        "district": "SPSR Nellore",
        "department": "District Agriculture Office",
        "designation": "District Agriculture Officer",
        "phone": "8331057174",
        "email": "jdanellore@gmail.com",
        "official_page": "https://spsnellore.ap.gov.in/"
    },
    "kakinada": {
        "district": "Kakinada",
        "department": "Agriculture Department, Kakinada",
        "designation": "Joint Director",
        "phone": "8886613528",
        "email": "jdanccell@gmail.com",
        "official_page": "https://kakinada.ap.gov.in/contact-directory/"
    },
    "krishna": {
        "district": "Krishna",
        "department": "District Agriculture Department",
        "designation": "District Agricultural Officer",
        "phone": "8331056857",
        "email": "agkri@gmail.com",
        "official_page": "https://krishna.ap.gov.in/district-officers-list/"
    }
}

INSURANCE_HISTORICAL_RECORDS = [
    {
        "state": "Andhra Pradesh",
        "district": "Kurnool",
        "crop": "Groundnut",
        "season": "Rabi",
        "programme": "PMFBY",
        "years": ["2024-25", "2025-26"],
        "record_type": "Historical notification",
        "status": "HISTORICAL_ONLY",
        "details": (
            "Archived Andhra Pradesh Rabi notification records listed "
            "Groundnut for Kurnool in these seasons. This does not establish "
            "coverage for Rabi 2026-27."
        ),
        "source_description": (
            "Archived notification copy consulted through a third-party mirror. "
            "Verify with the official department."
        ),
        "source_url": None
    }
]

INSURANCE_RELATED_NOTIFICATIONS = [
    {
        "state": "Andhra Pradesh",
        "districts_covered": [
            "Anantapuram", "Annamayya", "Chittoor", "Kakinada", "NTR",
            "SPSR Nellore", "Vizianagaram", "East Godavari", "Srikakulam",
            "Sri Sathyasai", "Tirupati", "Anakapalli", "Eluru", "Nandyal",
            "YSR Kadapa"
        ],
        "crop": "Mango",
        "season": "Rabi",
        "year": "2026-27",
        "programme": "RWBCIS",
        "record_type": "Current-season related notification",
        "details": (
            "An Andhra Pradesh Government notification concerns Mango "
            "coverage under RWBCIS for Rabi 2026-27. It does not establish "
            "coverage for other crops."
        ),
        "source_description": (
            "G.O.Ms.No.54, dated 14 October 2026. Notification copy consulted "
            "through a third-party mirror."
        ),
        "source_url": None
    }
]


def normalize_district(value):
    name = " ".join(
        (value or "").strip().casefold().replace("-", " ").split()
    )

    aliases = {
        "kadapa": "ysr kadapa",
        "cuddapah": "ysr kadapa",
        "ysr cuddapah": "ysr kadapa",
        "nellore": "spsr nellore",
        "anantapur": "ananthapuramu",
        "anantapuram": "ananthapuramu",
        "ananthapur": "ananthapuramu"
    }

    return aliases.get(name, name)


def districts_match(first, second):
    return normalize_district(first) == normalize_district(second)


@app.get("/api/insurance/contacts")
def get_agriculture_contacts(district: Optional[str] = None):
    if district:
        contact = AGRICULTURE_CONTACTS.get(normalize_district(district))

        if not contact:
            return {
                "success": True,
                "contact_found": False,
                "district": district,
                "message": "No district contact is currently listed in AgriNova's contact directory.",
                "state_agriculture_portal": "https://apagrisnet.gov.in/"
            }

        return {
            "success": True,
            "contact_found": True,
            "directory_checked_on": CONTACT_DIRECTORY_CHECKED_ON,
            "contact": {
                **contact,
                "source_status": (
                    "Contact information reproduced from a district government "
                    "listing. Confirm details before relying on them."
                )
            }
        }

    return {
        "success": True,
        "directory_checked_on": CONTACT_DIRECTORY_CHECKED_ON,
        "total_districts": len(AGRICULTURE_CONTACTS),
        "contacts": list(AGRICULTURE_CONTACTS.values())
    }


@app.get("/api/insurance/notifications")
def get_insurance_notifications(
    state: str = Query(..., min_length=1, max_length=100),
    district: str = Query(..., min_length=1, max_length=100),
    crop: str = Query(..., min_length=1, max_length=100),
    season: str = Query(..., min_length=1, max_length=50),
    programme: str = Query(..., min_length=1, max_length=20)
):
    def clean(value):
        return " ".join((value or "").strip().casefold().split())

    season_aliases = {
        "kharif": "Kharif",
        "rabi": "Rabi",
        "other": "Other",
        "other / not sure": "Other",
        "other/not sure": "Other",
        "not sure": "Other"
    }

    selected_season = season_aliases.get(clean(season))

    if not selected_season:
        raise HTTPException(
            422,
            detail={
                "message": "Invalid agricultural season.",
                "allowed_values": ["Kharif", "Rabi", "Other / Not sure"]
            }
        )

    programme_aliases = {
        "pmfby": "PMFBY",
        "rwbics": "RWBCIS",
        "both": "Both"
    }

    selected_programme = programme_aliases.get(clean(programme))

    if not selected_programme:
        raise HTTPException(
            422,
            detail={
                "message": "Invalid insurance programme.",
                "allowed_values": ["PMFBY", "RWBCIS", "Both"]
            }
        )

    selected_programmes = (
        ["PMFBY", "RWBCIS"]
        if selected_programme == "Both"
        else [selected_programme]
    )

    matching_history = []

    for record in INSURANCE_HISTORICAL_RECORDS:
        if (
            clean(record["state"]) == clean(state)
            and districts_match(record["district"], district)
            and clean(record["crop"]) == clean(crop)
            and clean(record["season"]) == clean(selected_season)
            and record["programme"] in selected_programmes
        ):
            matching_history.append(record)

    related_notifications = []

    for notice in INSURANCE_RELATED_NOTIFICATIONS:
        if clean(notice["state"]) != clean(state):
            continue

        if clean(notice["season"]) != clean(selected_season):
            continue

        if notice["programme"] not in selected_programmes:
            continue

        district_match = any(
            districts_match(item, district)
            for item in notice["districts_covered"]
        )

        crop_match = clean(notice["crop"]) == clean(crop)

        if district_match and crop_match:
            interpretation = (
                "The notification matches the selected district and crop. "
                "This is not a final eligibility decision."
            )
        elif district_match:
            interpretation = (
                "The selected district appears in this notification, but "
                "the notified crop differs from your selected crop."
            )
        elif crop_match:
            interpretation = (
                "The crop matches your selection, but the selected district "
                "is not listed in this notification."
            )
        else:
            interpretation = (
                "This notification concerns a different crop and does not "
                "list the selected district. It is displayed as related information."
            )

        related_notifications.append({
            **notice,
            "district_match": district_match,
            "crop_match": crop_match,
            "details": interpretation
        })

    district_contact = None

    if clean(state) == "andhra pradesh":
        contact = AGRICULTURE_CONTACTS.get(normalize_district(district))

        if contact:
            district_contact = {
                **contact,
                "directory_checked_on": CONTACT_DIRECTORY_CHECKED_ON,
                "source_status": (
                    "Contact information reproduced from a district government "
                    "listing. Confirm details before relying on them."
                )
            }

    return {
        "success": True,
        "selected_area": {
            "state": state.strip(),
            "district": district.strip(),
            "crop": crop.strip(),
            "season": selected_season,
            "programme": selected_programme
        },
        "dataset_as_of": INSURANCE_SOURCE_DATE,
        "current_eligibility_status": "NOT_VERIFIED",
        "current_verification_message": (
            "A matching current-season government notification has not been "
            "verified in AgriNova's available dataset. This does not mean the "
            "crop is ineligible or coverage is unavailable. Confirm the latest "
            "notified crop, area, insurer and enrolment deadline with the "
            "Agriculture Department or official portal."
        ),
        "matching_historical_records": matching_history,
        "related_notifications": related_notifications,
        "district_agriculture_contact": district_contact,
        "contact_directory_endpoint": "/api/insurance/contacts",
        "official_links": {
            "PMFBY_portal": "https://pmfby.gov.in/",
            "PMFBY_guidelines": "https://pmfby.gov.in/guidelines",
            "PMFBY_FAQ": "https://pmfby.gov.in/faq",
            "AP_Agriculture_Portal": "https://apagrisnet.gov.in/"
        },
        "helpline": "14447",
        "data_limitations": [
            "This is a manually maintained notification snapshot, not a live government feed.",
            "Historical coverage does not prove current-season eligibility.",
            "A missing record does not mean a crop or farmer is ineligible.",
            "District-name variations are normalized for matching.",
            "Contact information may change and should be confirmed with the relevant district office.",
            "Final eligibility depends on the current official notification, notified area, crop, season, insurer and applicable enrolment conditions."
        ]
    }
