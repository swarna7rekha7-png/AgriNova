
/* AgriNova frontend — complete updated replacement
   Uses the existing FastAPI backend at http://127.0.0.1:8000.
*/
"use strict";

const API_URL = ["localhost", "127.0.0.1"].includes(
  window.location.hostname
)
  ? "http://127.0.0.1:8000"
  : "";
let financeChart = null;
let seasonalChart = null;
let comparisonChart = null;
let marketPage = 0;
const MARKET_PAGE_SIZE = 20;
let currentUser = null;
let latestPlans = [];

const $ = (id) => document.getElementById(id);

const money = (value) => new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  maximumFractionDigits: 0
}).format(Number(value || 0));

const number = (value) => Number(value || 0);

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, ch => ({
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;"
}[ch]));

const show = (el, yes = true) => {
  if (el) el.hidden = !yes;
};

const setText = (id, value) => {
  if ($(id)) $(id).textContent = value ?? "";
};

function message(id, text, type = "") {
  const el = $(id);
  if (!el) return;

  el.textContent = text || "";
  el.className = `status-message ${type}`.trim();
}

function errorText(data, fallback = "Something went wrong.") {
  const detail = data?.detail;

  if (typeof detail === "string") return detail;
  if (detail?.message) return detail.message;

  if (Array.isArray(detail)) {
    return detail.map(x => x.msg || "Invalid input").join(", ");
  }

  return data?.message || fallback;
}

async function api(path, options = {}) {
  const config = {
    method: options.method || "GET",
    credentials: "include",
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.headers || {})
    },
    ...(options.body ? { body: JSON.stringify(options.body) } : {})
  };

  const response = await fetch(`${API_URL}${path}`, config);

  let data = {};

  try {
    data = await response.json();
  } catch (_) {}

  if (!response.ok) {
    const err = new Error(
      errorText(data, `Request failed (${response.status}).`)
    );

    err.status = response.status;
    err.data = data;

    throw err;
  }

  return data;
}

/* =========================================================
   AUTHENTICATION
========================================================= */

function setAuthTab(tab) {
  const login = $("loginForm");
  const register = $("registerForm");

  show(login, tab === "login");
  show(register, tab === "register");

  $("showLoginBtn")?.classList.toggle("active", tab === "login");
  $("showRegisterBtn")?.classList.toggle("active", tab === "register");

  setText("loginMessage", "");
  setText("registerMessage", "");
}

function displayUser(user) {
  currentUser = user;

  const name = user?.name || "Farmer";

  setText("profileName", name);
  setText("profileEmail", user?.email || "");
  setText("profileAvatar", name.trim().charAt(0).toUpperCase() || "F");

  show($("authScreen"), false);
  show($("appContainer"), true);

  initializePrivateDashboard();
}

function clearPrivateDashboard() {
  currentUser = null;
  latestPlans = [];

  [
    "incomeStat",
    "expenseStat",
    "savingsStat",
    "balanceStat"
  ].forEach(id => setText(id, "₹0"));

  if (financeChart) {
    financeChart.destroy();
    financeChart = null;
  }

  if (seasonalChart) {
    seasonalChart.destroy();
    seasonalChart = null;
  }

  if (comparisonChart) {
    comparisonChart.destroy();
    comparisonChart = null;
  }

  [
    "planResult",
    "seasonalResult",
    "advisorMessage"
  ].forEach(id => {
    if ($(id)) $(id).innerHTML = "";
  });

  show($("appContainer"), false);
  show($("authScreen"), true);

  setAuthTab("login");
}

async function handleLogin(event) {
  event.preventDefault();

  const btn = $("loginForm")?.querySelector('[type="submit"]');
  const email = $("loginEmail")?.value.trim();
  const password = $("loginPassword")?.value;

  if (btn) {
    btn.disabled = true;
    btn.textContent = "Signing in…";
  }

  try {
    const data = await api("/api/auth/login", {
      method: "POST",
      body: { email, password }
    });

    displayUser(data.user);

  } catch (err) {
    setText("loginMessage", err.message);

  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Login to AgriNova";
    }
  }
}

async function handleRegister(event) {
  event.preventDefault();

  const name = $("registerName")?.value.trim();
  const email = $("registerEmail")?.value.trim();
  const password = $("registerPassword")?.value;
  const confirm = $("confirmPassword")?.value;

  if (password !== confirm) {
    setText("registerMessage", "Passwords do not match.");
    return;
  }

  if (password.length < 8) {
    setText(
      "registerMessage",
      "Use a password with at least 8 characters."
    );
    return;
  }

  const btn = $("registerForm")?.querySelector('[type="submit"]');

  if (btn) {
    btn.disabled = true;
    btn.textContent = "Creating account…";
  }

  try {
    const data = await api("/api/auth/register", {
      method: "POST",
      body: { name, email, password }
    });

    if (data.user) {
      displayUser(data.user);
    } else {
      await api("/api/auth/login", {
        method: "POST",
        body: { email, password }
      });

      const me = await api("/api/auth/me");
      displayUser(me.user);
    }

  } catch (err) {
    setText("registerMessage", err.message);

  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Create My Account";
    }
  }
}

async function handleLogout() {
  const btn = $("logoutBtn");

  if (btn) {
    btn.disabled = true;
    btn.textContent = "Logging out…";
  }

  try {
    await api("/api/auth/logout", { method: "POST" });

  } catch (err) {
    console.warn("Logout request:", err.message);

  } finally {
    clearPrivateDashboard();

    if (btn) {
      btn.disabled = false;
      btn.textContent = "Logout";
    }
  }
}

async function bootstrapAuth() {
  show($("appContainer"), false);
  show($("authScreen"), true);

  try {
    const data = await api("/api/auth/me");

    if (data.authenticated && data.user) {
      displayUser(data.user);
    } else {
      setAuthTab("login");
    }

  } catch (_) {
    setAuthTab("login");
  }
}

/* =========================================================
   FINANCIAL PLANNER + OVERVIEW
========================================================= */

function renderFinanceChart(plan) {
  const canvas = $("financeChart");

  if (!canvas || !window.Chart) return;

  if (financeChart) financeChart.destroy();

  financeChart = new Chart(canvas, {
    type: "bar",

    data: {
      labels: [
        "Expected income",
        "Expected expenses",
        "Available savings"
      ],

      datasets: [{
        label: "Amount (₹)",

        data: [
          number(plan?.expected_income),
          number(plan?.expected_expenses),
          number(plan?.available_savings)
        ],

        backgroundColor: [
          "#398b58",
          "#e9a14e",
          "#659bd3"
        ],

        borderRadius: 8
      }]
    },

    options: {
      responsive: true,
      maintainAspectRatio: false,

      plugins: {
        legend: { display: false }
      },

      scales: {
        y: {
          beginAtZero: true,

          ticks: {
            callback: v =>
              "₹" + Number(v).toLocaleString("en-IN")
          }
        }
      }
    }
  });
}

function updateDashboard(plan) {
  if (!plan) {
    [
      "incomeStat",
      "expenseStat",
      "savingsStat",
      "balanceStat"
    ].forEach(id => setText(id, "₹0"));

    renderFinanceChart({});
    return;
  }

  const income = number(plan.expected_income);
  const expenses = number(plan.expected_expenses);
  const savings = number(plan.available_savings);

  const balance = plan.projected_balance != null
    ? number(plan.projected_balance)
    : income - expenses + savings;

  setText("incomeStat", money(income));
  setText("expenseStat", money(expenses));
  setText("savingsStat", money(savings));
  setText("balanceStat", money(balance));

  renderFinanceChart(plan);
}

async function loadSavedPlans() {
  try {
    const data = await api("/api/plans");

    latestPlans = Array.isArray(data)
      ? data
      : (data.plans || data.records || []);

    updateDashboard(latestPlans[0] || null);

  } catch (err) {
    if (err.status !== 401) {
      console.error("Could not load saved plans:", err);
    }
  }
}

async function submitFinancialPlan(event) {
  event.preventDefault();

  const button = $("planForm")?.querySelector('[type="submit"]');

  const body = {
    crop: $("crop")?.value.trim(),
    expected_income: number($("income")?.value),
    expected_expenses: number($("expenses")?.value),
    available_savings: number($("savings")?.value)
  };

  if (
    !body.crop ||
    body.expected_income < 0 ||
    body.expected_expenses < 0 ||
    body.available_savings < 0
  ) {
    return;
  }

  if (button) {
    button.disabled = true;
    button.textContent = "Calculating…";
  }

  try {
    const data = await api("/api/plan", {
      method: "POST",
      body
    });

    const projected = data.projected_balance ??
      (
        body.expected_income -
        body.expected_expenses +
        body.available_savings
      );

    const result = $("planResult");

    if (result) {
      result.innerHTML = `
        <h3>Financial plan calculated</h3>

        <p><strong>${esc(body.crop)}</strong></p>

        <p>
          Expected income:
          <strong>${money(body.expected_income)}</strong>
        </p>

        <p>
          Expected expenses:
          <strong>${money(body.expected_expenses)}</strong>
        </p>

        <p>
          Available savings:
          <strong>${money(body.available_savings)}</strong>
        </p>

        <p>
          Projected balance:
          <strong>${money(projected)}</strong>
        </p>

        <small>
          ${esc(data.advice || data.note ||
            "This is an estimate based on the figures you entered.")}
        </small>
      `;

      result.classList.add("visible");
    }

    await loadSavedPlans();
    await loadFinancialAdvisory();

  } catch (err) {
    const result = $("planResult");

    if (result) {
      result.innerHTML =
        `<p class="error-text">${esc(err.message)}</p>`;
    }

  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = "Calculate Financial Plan →";
    }
  }
}

/* =========================================================
   SEASONAL FORECAST
========================================================= */

let monthCounter = 0;

function addMonthRow(monthName = "") {
  const container = $("monthlyEntries");

  if (!container) return;

  monthCounter += 1;

  const defaultMonth = monthName || `Month ${monthCounter}`;
  const row = document.createElement("div");

  row.className = "monthly-entry";

  row.innerHTML = `
    <div class="month-entry-top">
      <strong class="month-number">${esc(defaultMonth)}</strong>

      <button type="button" class="remove-month-btn">
        Remove
      </button>
    </div>

    <div class="form-grid">

      <div class="form-group">
        <label>Month name</label>
        <input
          class="month-name"
          value="${esc(defaultMonth)}"
          maxlength="40"
          required
        >
      </div>

      <div class="form-group">
        <label>Expected income (₹)</label>
        <input
          class="month-income"
          type="number"
          min="0"
          step="0.01"
          value="0"
          required
        >
      </div>

      <div class="form-group">
        <label>Expected expenses (₹)</label>
        <input
          class="month-expenses"
          type="number"
          min="0"
          step="0.01"
          value="0"
          required
        >
      </div>

    </div>
  `;

  row.querySelector(".remove-month-btn").addEventListener("click", () => {
    row.remove();
    renumberMonths();
  });

  row.querySelector(".month-name").addEventListener("input", renumberMonths);

  container.appendChild(row);

  renumberMonths();
}

function renumberMonths() {
  document.querySelectorAll(
    "#monthlyEntries .monthly-entry"
  ).forEach((row, i) => {
    const heading = row.querySelector(".month-number");
    const input = row.querySelector(".month-name");

    if (heading && input) {
      heading.textContent =
        `Month ${i + 1}: ${input.value || ""}`;
    }
  });
}

function getSeasonalMonths() {
  return [
    ...document.querySelectorAll(
      "#monthlyEntries .monthly-entry"
    )
  ].map((row, i) => ({
    month:
      row.querySelector(".month-name")?.value.trim() ||
      `Month ${i + 1}`,

    expected_income: number(
      row.querySelector(".month-income")?.value
    ),

    expected_expenses: number(
      row.querySelector(".month-expenses")?.value
    )
  }));
}

function renderSeasonalChart(months, startingBalance) {
  if (!window.Chart || !$("seasonalChart")) return;

  if (seasonalChart) seasonalChart.destroy();

  let balance = number(startingBalance);

  const balances = months.map(m => {
    balance +=
      number(m.expected_income) -
      number(m.expected_expenses);

    return balance;
  });

  seasonalChart = new Chart($("seasonalChart"), {
    type: "line",

    data: {
      labels: months.map(m => m.month),

      datasets: [
        {
          label: "Income",
          data: months.map(m => number(m.expected_income)),
          borderColor: "#398b58",
          backgroundColor: "#398b5820",
          tension: .3
        },
        {
          label: "Expenses",
          data: months.map(m => number(m.expected_expenses)),
          borderColor: "#e9a14e",
          backgroundColor: "#e9a14e20",
          tension: .3
        },
        {
          label: "Closing balance",
          data: balances,
          borderColor: "#659bd3",
          backgroundColor: "#659bd320",
          tension: .3
        }
      ]
    },

    options: {
      responsive: true,
      maintainAspectRatio: false,

      interaction: {
        intersect: false,
        mode: "index"
      },

      scales: {
        y: {
          ticks: {
            callback: v =>
              "₹" + Number(v).toLocaleString("en-IN")
          }
        }
      }
    }
  });
}

async function submitSeasonalPlan(event) {
  event.preventDefault();

  const crop = $("seasonalCrop")?.value.trim();
  const starting_balance = number($("startingBalance")?.value);
  const months = getSeasonalMonths();

  if (!crop || !months.length) {
    if ($("seasonalResult")) {
      $("seasonalResult").innerHTML =
        "<p>Please enter a crop and at least one month.</p>";
    }

    return;
  }

  if (
    months.some(m =>
      !m.month ||
      m.expected_income < 0 ||
      m.expected_expenses < 0
    )
  ) {
    if ($("seasonalResult")) {
      $("seasonalResult").innerHTML =
        "<p>Please enter valid month names and amounts.</p>";
    }

    return;
  }

  const button = $("seasonalSubmitBtn");

  if (button) {
    button.disabled = true;
    button.textContent = "Generating…";
  }

  try {
    const data = await api("/api/seasonal-plan", {
      method: "POST",
      body: {
        crop,
        starting_balance,
        months
      }
    });

    const totalIncome = months.reduce(
      (s, m) => s + m.expected_income,
      0
    );

    const totalExpenses = months.reduce(
      (s, m) => s + m.expected_expenses,
      0
    );

    const ending =
      starting_balance + totalIncome - totalExpenses;

    const result = $("seasonalResult");

    if (result) {
      result.innerHTML = `
        <h3>Seasonal forecast generated</h3>

        <div class="forecast-summary">

          <div class="forecast-metric">
            <small>Total expected income</small>
            <strong>${money(totalIncome)}</strong>
          </div>

          <div class="forecast-metric">
            <small>Total expected expenses</small>
            <strong>${money(totalExpenses)}</strong>
          </div>

          <div class="forecast-metric">
            <small>Projected closing balance</small>
            <strong>
              ${money(
                data.projected_closing_balance ??
                data.ending_balance ??
                ending
              )}
            </strong>
          </div>

        </div>

        <div class="forecast-table-wrap">
          <table class="forecast-table">

            <thead>
              <tr>
                <th>Month</th>
                <th>Income</th>
                <th>Expenses</th>
                <th>Net cash flow</th>
              </tr>
            </thead>

            <tbody>
              ${months.map(m => `
                <tr>
                  <td>${esc(m.month)}</td>

                  <td>${money(m.expected_income)}</td>

                  <td>${money(m.expected_expenses)}</td>

                  <td class="${
                    m.expected_income - m.expected_expenses < 0
                      ? "negative-balance"
                      : "positive-balance"
                  }">
                    ${money(
                      m.expected_income - m.expected_expenses
                    )}
                  </td>
                </tr>
              `).join("")}
            </tbody>

          </table>
        </div>

        <small>
          ${esc(
            data.note ||
            "Forecasts are estimates and depend on the figures entered."
          )}
        </small>
      `;
    }

    renderSeasonalChart(months, starting_balance);

  } catch (err) {
    if ($("seasonalResult")) {
      $("seasonalResult").innerHTML =
        `<p class="error-text">${esc(err.message)}</p>`;
    }

  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = "Generate Seasonal Forecast →";
    }
  }
}

/* =========================================================
   MANDI PRICE EXPLORER
========================================================= */

function fillSelect(select, values, firstLabel) {
  if (!select) return;

  const previous = select.value;

  select.innerHTML =
    `<option value="">${esc(firstLabel)}</option>` +
    (values || []).map(v =>
      `<option value="${esc(v)}">${esc(v)}</option>`
    ).join("");

  if ([...select.options].some(o => o.value === previous)) {
    select.value = previous;
  }
}

async function loadMarketFilters() {
  try {
    const data = await api("/api/market-prices/filters");

    fillSelect(
      $("marketStateFilter"),
      data.states || [],
      "All States"
    );

    fillSelect(
      $("marketDistrictFilter"),
      data.districts || [],
      "All Districts"
    );

    fillSelect(
      $("marketNameFilter"),
      data.markets || [],
      "All Markets"
    );

    fillSelect(
      $("marketCommodityFilter"),
      data.commodities || [],
      "All Commodities"
    );

  } catch (err) {
    message(
      "marketDataStatus",
      `Could not load filters: ${err.message}`,
      "error"
    );
  }
}

function marketQuery() {
  const params = new URLSearchParams({
    limit: String(MARKET_PAGE_SIZE),
    offset: String(marketPage * MARKET_PAGE_SIZE)
  });

  const fields = {
    state: $("marketStateFilter")?.value,
    district: $("marketDistrictFilter")?.value,
    market: $("marketNameFilter")?.value,
    commodity: $("marketCommodityFilter")?.value
  };

  Object.entries(fields).forEach(([k, v]) => {
    if (v) params.set(k, v);
  });

  return params;
}

function renderMarketRows(records) {
  const body = $("marketPricesTableBody");

  if (!body) return;

  if (!records?.length) {
    body.innerHTML = `
      <tr>
        <td colspan="9" class="market-empty">
          No matching records found.
        </td>
      </tr>
    `;

    return;
  }

  body.innerHTML = records.map(r => `
    <tr>
      <td>${esc(r.commodity)}</td>
      <td>${esc(r.state)}</td>
      <td>${esc(r.district)}</td>
      <td>${esc(r.market)}</td>
      <td>${esc(r.variety || r.grade || "—")}</td>
      <td>${money(r.minimum_price ?? r.min_price)}</td>
      <td>${money(r.maximum_price ?? r.max_price)}</td>
      <td>${money(r.modal_price)}</td>
      <td>${esc(r.arrival_date || "—")}</td>
    </tr>
  `).join("");
}

async function loadMarketPrices() {
  message(
    "marketDataStatus",
    "Loading market records…",
    "loading"
  );

  try {
    const data = await api(
      `/api/market-prices?${marketQuery().toString()}`
    );

    renderMarketRows(data.records || []);

    setText(
      "marketRecordCount",
      Number(
        data.total_records ??
        data.returned_records ??
        0
      ).toLocaleString("en-IN")
    );

    setText(
      "marketArrivalDate",
      data.latest_arrival_date ||
      data.file_last_modified ||
      "Dataset snapshot"
    );

    setText(
      "marketSource",
      data.source || "Government dataset"
    );

    const total = number(data.total_records);

    const pages = Math.max(
      1,
      Math.ceil(total / MARKET_PAGE_SIZE)
    );

    setText(
      "marketPageInfo",
      `Page ${marketPage + 1} of ${pages}`
    );

    if ($("marketPrevBtn")) {
      $("marketPrevBtn").disabled = marketPage <= 0;
    }

    if ($("marketNextBtn")) {
      $("marketNextBtn").disabled =
        (marketPage + 1) >= pages;
    }

    message(
      "marketDataStatus",
      data.data_note ||
      `Showing ${
        data.returned_records ??
        (data.records || []).length
      } records.`,
      "success"
    );

  } catch (err) {
    renderMarketRows([]);

    message(
      "marketDataStatus",
      err.message,
      "error"
    );
  }
}

/* =========================================================
   MARKET COMPARISON — FIXED
========================================================= */

// Safely convert numeric prices into numbers.
// Handles ₹9,330, "9,330", "9330" and numeric values.
function parseMarketPrice(value) {
  if (
    value === null ||
    value === undefined ||
    value === ""
  ) {
    return null;
  }

  if (typeof value === "number") {
    return Number.isFinite(value) && value >= 0
      ? value
      : null;
  }

  const cleaned = String(value)
    .replace(/[₹,\s]/g, "")
    .replace(/[^0-9.-]/g, "");

  if (
    !cleaned ||
    cleaned === "-" ||
    cleaned === "."
  ) {
    return null;
  }

  const parsed = Number(cleaned);

  return Number.isFinite(parsed) && parsed >= 0
    ? parsed
    : null;
}

function getRecordModalPrice(record) {
  const possibleFields = [
    "modal_price",
    "modalPrice",
    "modal",
    "modal_rate",
    "modalRate"
  ];

  for (const field of possibleFields) {
    const value = parseMarketPrice(record?.[field]);

    if (value !== null) {
      return value;
    }
  }

  return null;
}

function getRecordMinimumPrice(record) {
  return parseMarketPrice(
    record?.minimum_price ??
    record?.min_price ??
    record?.minPrice
  );
}

function getRecordMaximumPrice(record) {
  return parseMarketPrice(
    record?.maximum_price ??
    record?.max_price ??
    record?.maxPrice
  );
}

function formatMarketPrice(value) {
  return value === null || value === undefined
    ? "—"
    : money(value);
}

async function loadMarketComparison() {
  const commodity = $("comparisonCommodity")?.value.trim();
  const state = $("comparisonState")?.value.trim();
  const district = $("comparisonDistrict")?.value.trim();

  if (!commodity || !state) {
    message(
      "comparisonStatus",
      "Enter both a commodity and a state.",
      "error"
    );

    return;
  }

  message(
    "comparisonStatus",
    "Comparing available market records…",
    "loading"
  );

  const params = new URLSearchParams({
    commodity,
    state
  });

  if (district) {
    params.set("district", district);
  }

  try {
    const data = await api(
      `/api/market-prices/comparison?${params.toString()}`
    );

    const records = Array.isArray(data.records)
      ? data.records
      : [];

    // Convert each record's modal price safely.
    const validRecords = records
      .map(record => ({
        ...record,
        parsed_modal_price: getRecordModalPrice(record)
      }))
      .filter(record =>
        record.parsed_modal_price !== null
      );

    setText(
      "comparisonMarketCount",
      data.markets_count ??
      data.total_records ??
      records.length
    );

    // Read backend summary values, supporting both
    // numeric and object response formats.
    const backendHigh = data.highest_modal_price;
    const backendLow = data.lowest_modal_price;

    const backendHighPrice = parseMarketPrice(
      typeof backendHigh === "object" && backendHigh !== null
        ? (
            backendHigh.price ??
            backendHigh.modal_price ??
            backendHigh.modalPrice
          )
        : backendHigh
    );

    const backendLowPrice = parseMarketPrice(
      typeof backendLow === "object" && backendLow !== null
        ? (
            backendLow.price ??
            backendLow.modal_price ??
            backendLow.modalPrice
          )
        : backendLow
    );

    // Calculate the highest and lowest values from records.
    const calculatedHigh = validRecords.length
      ? validRecords.reduce((a, b) =>
          a.parsed_modal_price >= b.parsed_modal_price
            ? a
            : b
        )
      : null;

    const calculatedLow = validRecords.length
      ? validRecords.reduce((a, b) =>
          a.parsed_modal_price <= b.parsed_modal_price
            ? a
            : b
        )
      : null;

    const highPrice =
      backendHighPrice ??
      calculatedHigh?.parsed_modal_price ??
      null;

    const lowPrice =
      backendLowPrice ??
      calculatedLow?.parsed_modal_price ??
      null;

    const highMarket =
      (
        typeof backendHigh === "object" &&
        backendHigh !== null
          ? backendHigh.market
          : null
      ) ||
      data.highest_market ||
      calculatedHigh?.market ||
      "";

    const lowMarket =
      (
        typeof backendLow === "object" &&
        backendLow !== null
          ? backendLow.market
          : null
      ) ||
      data.lowest_market ||
      calculatedLow?.market ||
      "";

    // Highest and lowest price cards.
    setText(
      "comparisonHighest",
      formatMarketPrice(highPrice)
    );

    setText(
      "comparisonHighestMarket",
      highMarket
    );

    setText(
      "comparisonLowest",
      formatMarketPrice(lowPrice)
    );

    setText(
      "comparisonLowestMarket",
      lowMarket
    );

    // Calculate price difference from valid values.
    const difference =
      highPrice !== null && lowPrice !== null
        ? highPrice - lowPrice
        : parseMarketPrice(data.price_difference);

    setText(
      "comparisonDifference",
      formatMarketPrice(difference)
    );

    setText(
      "comparisonQualityWarning",
      data.quality_warning ||
      data.warning ||
      ""
    );

    setText(
      "comparisonDataNote",
      data.data_note || ""
    );

    // Comparison table.
    const body = $("comparisonTableBody");

    if (body) {
      if (records.length) {
        body.innerHTML = records.map(record => {
          const modalPrice = getRecordModalPrice(record);
          const minimumPrice = getRecordMinimumPrice(record);
          const maximumPrice = getRecordMaximumPrice(record);

          return `
            <tr>
              <td>${esc(record.market || "—")}</td>

              <td>${esc(record.district || "—")}</td>

              <td>${esc(record.commodity || "—")}</td>

              <td>${formatMarketPrice(minimumPrice)}</td>

              <td>${formatMarketPrice(maximumPrice)}</td>

              <td>${formatMarketPrice(modalPrice)}</td>

              <td>${esc(record.arrival_date || "—")}</td>
            </tr>
          `;
        }).join("");

      } else {
        body.innerHTML = `
          <tr>
            <td colspan="7" class="market-empty">
              No matching market observations.
            </td>
          </tr>
        `;
      }
    }

    // Comparison chart: only valid modal prices.
    if (window.Chart && $("comparisonChart")) {
      if (comparisonChart) {
        comparisonChart.destroy();
        comparisonChart = null;
      }

      comparisonChart = new Chart(
        $("comparisonChart"),
        {
          type: "bar",

          data: {
            labels: validRecords.map(
              record => record.market || "Market"
            ),

            datasets: [{
              label: "Modal price (₹)",

              data: validRecords.map(
                record => record.parsed_modal_price
              ),

              backgroundColor: "#398b58",
              borderRadius: 6
            }]
          },

          options: {
            responsive: true,
            maintainAspectRatio: false,

            plugins: {
              legend: {
                display: false
              }
            },

            scales: {
              y: {
                beginAtZero: true,

                ticks: {
                  callback: value =>
                    "₹" + Number(value).toLocaleString("en-IN")
                }
              }
            }
          }
        }
      );
    }

    const statusText = validRecords.length
      ? `Compared ${validRecords.length} observations with valid modal prices.`
      : records.length
        ? "Records were returned, but no valid modal prices were available."
        : "No matching market observations were returned.";

    message(
      "comparisonStatus",
      data.message || statusText,
      validRecords.length ? "success" : "error"
    );

  } catch (err) {
    message(
      "comparisonStatus",
      err.message,
      "error"
    );
  }
}

/* =========================================================
   PERSONAL FINANCIAL ADVISOR
========================================================= */

async function loadFinancialAdvisory() {
  const target = $("advisorMessage");

  if (!target) return;

  target.innerHTML =
    "<p>Preparing insights from your saved financial records…</p>";

  try {
    const data = await api("/api/advisory");

    const profile = data.profile || {};
    const summary = data.financial_summary || {};
    const actual = data.actual_transactions || {};
    const recommendations = data.recommendations || [];

    target.innerHTML = `
      <div class="advisor-summary">

        <p>
          <strong>Crop / business:</strong>
          ${esc(profile.crop_or_business || "Not specified")}
        </p>

        <p>
          <strong>Projected balance:</strong>
          ${money(summary.projected_balance)}
        </p>

        <p>
          <strong>Recorded cash flow:</strong>
          ${money(actual.net_recorded_cash_flow)}
        </p>

        ${data.risk_indicator
          ? `<p>
               <strong>Risk indicator:</strong>
               ${esc(data.risk_indicator)}
             </p>`
          : ""}

      </div>

      ${data.seasonal_warnings?.length
        ? `<div class="alert-box">
             <h3>Seasonal observations</h3>

             <ul>
               ${data.seasonal_warnings.map(x =>
                 `<li>${esc(
                   typeof x === "string"
                     ? x
                     : x.message || x.title
                 )}</li>`
               ).join("")}
             </ul>
           </div>`
        : ""}

      <div class="recommendation-list">

        ${recommendations.map(r => `
          <article class="recommendation-item">

            <strong>${esc(r.title)}</strong>

            <span>${esc(r.priority || "Information")}</span>

            <p>${esc(r.explanation || "")}</p>

            <small>${esc(r.action || "")}</small>

          </article>
        `).join("")}

      </div>

      <small>${esc(data.important_note || "")}</small>

      <button
        type="button"
        id="refreshAdvisorBtn"
        class="secondary-button"
      >
        Refresh insights
      </button>
    `;

    $("refreshAdvisorBtn")?.addEventListener(
      "click",
      loadFinancialAdvisory
    );

  } catch (err) {
    target.innerHTML = `
      <p>${esc(err.message)}</p>

      <button
        type="button"
        id="refreshAdvisorBtn"
        class="secondary-button"
      >
        Try again
      </button>
    `;

    $("refreshAdvisorBtn")?.addEventListener(
      "click",
      loadFinancialAdvisory
    );
  }
}

/* =========================================================
   INSURANCE EXPLORER
========================================================= */

function initializeInsuranceExplorer() {
  const section = $("insurance-guide");

  if (
    !section ||
    $("insuranceEligibilityExplorer")
  ) {
    return;
  }

  const panel = document.createElement("div");

  panel.id = "insuranceEligibilityExplorer";
  panel.className = "panel insurance-explorer";

  panel.innerHTML = `
    <div class="panel-header">

      <div>
        <span class="section-eyebrow">
          LOCATION-BASED LOOKUP
        </span>

        <h3>Crop Insurance Notification Explorer</h3>

        <p>
          Review current-season verification, archived notifications
          and district support.
        </p>
      </div>

    </div>

    <div class="market-filters insurance-filters">

      <div class="form-group">
        <label for="insuranceState">State</label>

        <input
          id="insuranceState"
          value="Andhra Pradesh"
          autocomplete="address-level1"
        >
      </div>

      <div class="form-group">
        <label for="insuranceDistrict">District</label>

        <input
          id="insuranceDistrict"
          placeholder="e.g. Kurnool"
          autocomplete="address-level2"
        >
      </div>

      <div class="form-group">
        <label for="insuranceCrop">Crop</label>

        <input
          id="insuranceCrop"
          placeholder="e.g. Groundnut"
        >
      </div>

      <div class="form-group">
        <label for="insuranceSeason">Season</label>

        <select id="insuranceSeason">
          <option value="Kharif">Kharif</option>
          <option value="Rabi">Rabi</option>
          <option value="Other / Not sure">Other / Not sure</option>
        </select>
      </div>

      <div class="form-group">
        <label for="insuranceProgramme">Programme</label>

        <select id="insuranceProgramme">
          <option value="Both">Both programmes</option>
          <option value="PMFBY">PMFBY</option>
          <option value="RWBCIS">RWBCIS</option>
        </select>
      </div>

    </div>

    <div class="form-actions">
      <button
        type="button"
        id="checkInsuranceBtn"
        class="primary-button"
      >
        Check Notifications →
      </button>
    </div>

    <p
      id="insuranceStatus"
      class="status-message"
      aria-live="polite"
    ></p>

    <div
      id="insuranceResults"
      class="insurance-results"
      aria-live="polite"
    ></div>
  `;

  section.appendChild(panel);

  $("checkInsuranceBtn")?.addEventListener(
    "click",
    loadInsuranceNotifications
  );
}

function insuranceValue(value, fallback = "Not provided") {
  return value === null ||
    value === undefined ||
    value === ""
      ? fallback
      : String(value);
}

function insuranceRecordYears(record) {
  const years =
    record.years ||
    record.financial_years ||
    record.seasons_covered;

  if (Array.isArray(years)) {
    return years.join(", ");
  }

  return insuranceValue(
    years || record.year || record.financial_year,
    "Year not specified"
  );
}

function insuranceRecordDetails(record) {
  return (
    record.details ||
    record.description ||
    record.notes ||
    record.notification_details ||
    "Archived notification data only. Confirm the current season with the Agriculture Department."
  );
}

function renderInsuranceHistoricalRecord(record) {
  const years = insuranceRecordYears(record);

  const source =
    record.source ||
    record.source_name ||
    record.publisher ||
    "Source not specified";

  const sourceUrl = record.source_url || record.url;

  const status =
    record.status ||
    record.record_status ||
    "Historical record";

  const programme =
    record.programme ||
    record.scheme ||
    record.insurance_scheme ||
    "Programme not specified";

  const crop =
    record.crop ||
    record.commodity ||
    "Crop not specified";

  const season = record.season || "Season not specified";

  const district =
    record.district ||
    record.district_name ||
    "District not specified";

  const details = insuranceRecordDetails(record);

  return `
    <article class="historical-record-card">

      <div class="insurance-record-top">

        <span class="insurance-record-tag">
          ARCHIVED RECORD
        </span>

        <span class="insurance-record-status">
          ${esc(status)}
        </span>

      </div>

      <h5>${esc(crop)} · ${esc(season)}</h5>

      <div class="insurance-record-meta">

        <span>
          <b>Area</b>
          ${esc(district)}${
            record.state
              ? `, ${esc(record.state)}`
              : ""
          }
        </span>

        <span>
          <b>Programme</b>
          ${esc(programme)}
        </span>

        <span>
          <b>Recorded years</b>
          ${esc(years)}
        </span>

      </div>

      <p>${esc(details)}</p>

      <div class="insurance-record-source">

        <span>Source: ${esc(source)}</span>

        ${sourceUrl
          ? ` · <a
                 href="${esc(sourceUrl)}"
                 target="_blank"
                 rel="noopener noreferrer"
               >View source</a>`
          : ""}

      </div>

    </article>
  `;
}

function renderInsuranceOtherNotification(record, selected) {
  const crop =
    record.crop ||
    record.commodity ||
    "Crop not specified";

  const district =
    record.district ||
    record.district_name ||
    "District not specified";

  const season = record.season || "Season not specified";

  const programme =
    record.programme ||
    record.scheme ||
    "Programme not specified";

  const reasons = [];

  if (
    record.crop_match === false ||
    String(crop).toLowerCase() !==
      String(selected.crop).toLowerCase()
  ) {
    reasons.push("different crop");
  }

  if (
    record.district_match === false ||
    (
      district !== "District not specified" &&
      String(district).toLowerCase() !==
        String(selected.district).toLowerCase()
    )
  ) {
    reasons.push("different district");
  }

  const mismatch = reasons.length
    ? reasons.join(" · ")
    : "Not confirmed as an exact crop-and-district match";

  const url = record.source_url || record.url;

  return `
    <article class="notification-card notification-card--other">

      <div class="insurance-record-top">

        <span class="insurance-record-tag">
          OTHER DATASET ENTRY
        </span>

        <span class="insurance-mismatch">
          ${esc(mismatch)}
        </span>

      </div>

      <h5>${esc(crop)} · ${esc(season)}</h5>

      <p>${esc(district)} · ${esc(programme)}</p>

      ${
        record.insurance_company || record.company
          ? `<small>
               Insurer:
               ${esc(
                 record.insurance_company ||
                 record.company
               )}
             </small>`
          : ""
      }

      ${
        record.notification_date
          ? `<small>
               Notification date:
               ${esc(record.notification_date)}
             </small>`
          : ""
      }

      ${
        url
          ? `<div class="insurance-record-source">
               <a
                 href="${esc(url)}"
                 target="_blank"
                 rel="noopener noreferrer"
               >
                 View notification source
               </a>
             </div>`
          : ""
      }

      <p class="insurance-inline-warning">
        This entry is shown for transparency only.
        It is not a matching coverage record for your
        selected crop and district.
      </p>

    </article>
  `;
}

async function loadInsuranceNotifications() {
  const state = $("insuranceState")?.value.trim();
  const district = $("insuranceDistrict")?.value.trim();
  const crop = $("insuranceCrop")?.value.trim();

  const season =
    $("insuranceSeason")?.value ||
    "Other / Not sure";

  const programme =
    $("insuranceProgramme")?.value ||
    "Both";

  if (!state || !district || !crop) {
    message(
      "insuranceStatus",
      "Enter state, district and crop to check available records.",
      "error"
    );

    return;
  }

  const button = $("checkInsuranceBtn");

  if (button) {
    button.disabled = true;
    button.textContent = "Checking records…";
  }

  const params = new URLSearchParams({
    state,
    district,
    crop,
    season,
    programme
  });

  message(
    "insuranceStatus",
    "Checking current verification and archived records…",
    "loading"
  );

  try {
    const data = await api(
      `/api/insurance/notifications?${params.toString()}`
    );

    const results = $("insuranceResults");

    if (!results) return;

    const contacts =
      data.district_agriculture_contact || {};

    const historical =
      Array.isArray(data.matching_historical_records)
        ? data.matching_historical_records
        : [];

    const notifications =
      Array.isArray(data.related_notifications)
        ? data.related_notifications
        : [];

    const links =
      Array.isArray(data.official_links)
        ? data.official_links
        : [];

    const selected = data.selected_area || {};

    const status = String(
      data.current_eligibility_status ||
      "NOT_VERIFIED"
    ).toUpperCase();

    const verified = [
      "AVAILABLE",
      "VERIFIED",
      "ELIGIBLE"
    ].includes(status);

    const unavailable = [
      "UNAVAILABLE",
      "NOT_AVAILABLE"
    ].includes(status);

    const statusClass = verified
      ? "is-verified"
      : unavailable
        ? "is-unavailable"
        : "is-unverified";

    const statusTitle = verified
      ? "CURRENT NOTIFICATION FOUND"
      : unavailable
        ? "NO CURRENT NOTIFICATION FOUND"
        : "NOT VERIFIED";

    const currentMessage =
      data.current_verification_message ||
      "A matching current-season government notification has not been verified in AgriNova's available dataset. This does not mean the crop is ineligible or coverage is unavailable. Confirm the latest notified crop, area, insurer and enrolment deadline with the Agriculture Department or official portal.";

    const historicalCount =
      data.matching_historical_records_count ??
      historical.length;

    const datasetDate =
      data.dataset_as_of ||
      data.checked_at ||
      "Date not supplied";

    const contactName =
      contacts.officer_name ||
      contacts.name ||
      contacts.office ||
      "District Agriculture Department";

    const contactPhone =
      contacts.phone ||
      contacts.mobile ||
      contacts.telephone;

    const contactEmail = contacts.email;

    const contactUrl =
      contacts.url ||
      contacts.website ||
      contacts.official_page;

    results.innerHTML = `
      <div class="insurance-filter-summary">

        <span>
          <b>Crop</b>
          ${esc(crop)}
        </span>

        <span>
          <b>Location</b>
          ${esc(selected.district || district)},
          ${esc(selected.state || state)}
        </span>

        <span>
          <b>Season</b>
          ${esc(season)}
        </span>

        <span>
          <b>Programme</b>
          ${esc(programme)}
        </span>

      </div>

      <section class="insurance-status-card ${statusClass}">

        <div class="insurance-status-heading">

          <div>
            <span class="section-eyebrow">
              CURRENT-SEASON VERIFICATION
            </span>

            <h4>${esc(statusTitle)}</h4>
          </div>

          <span class="insurance-status-symbol">
            ${verified ? "✓" : "!"}
          </span>

        </div>

        <p>${esc(currentMessage)}</p>

        <div class="insurance-status-foot">

          <span>
            Dataset checked: ${esc(datasetDate)}
          </span>

          <span>
            ${verified
              ? "Current notification found"
              : "Current coverage not confirmed"}
          </span>

        </div>

      </section>

      <div class="insurance-stat-grid">

        <article class="insurance-stat">

          <span class="insurance-stat-icon">📂</span>

          <div>
            <strong>${esc(historicalCount)}</strong>

            <span>Historical matches</span>

            <small>
              Records matching crop, district and season
            </small>
          </div>

        </article>

        <article class="insurance-stat">

          <span class="insurance-stat-icon">🔎</span>

          <div>
            <strong>${esc(notifications.length)}</strong>

            <span>Other notifications</span>

            <small>
              Additional dataset entries, not assumed to match
            </small>
          </div>

        </article>

        <article class="insurance-stat">

          <span class="insurance-stat-icon">📍</span>

          <div>
            <strong>${esc(season)}</strong>

            <span>Selected season</span>

            <small>${esc(programme)} programme filter</small>
          </div>

        </article>

      </div>

      <section class="insurance-section-block">

        <div class="insurance-section-heading">

          <div>
            <span class="section-eyebrow">
              ARCHIVED COVERAGE INFORMATION
            </span>

            <h4>Historical notification records</h4>

            <p>
              These are historical records, not confirmation
              of current-season eligibility.
            </p>
          </div>

          <span class="insurance-count">
            ${historical.length} found
          </span>

        </div>

        ${
          historical.length
            ? `<div class="historical-record-list">
                 ${historical
                   .map(renderInsuranceHistoricalRecord)
                   .join("")}
               </div>`
            : `
              <div class="insurance-empty-state">

                <span>📂</span>

                <h5>No matching historical records</h5>

                <p>
                  No historical record matching this crop,
                  district and season was returned for the
                  selected filters.
                </p>

                <small>
                  This does not prove that the crop is ineligible.
                  It means this dataset did not return a matching
                  historical record.
                </small>

                ${
                  season === "Other / Not sure"
                    ? `<small class="insurance-hint">
                         Try selecting Kharif or Rabi if you
                         know the crop season. “Other / Not sure”
                         only searches records classified under
                         that season.
                       </small>`
                    : ""
                }

              </div>
            `
        }

      </section>

      <section class="insurance-section-block">

        <div class="insurance-section-heading">

          <div>
            <span class="section-eyebrow">
              ADDITIONAL DATASET INFORMATION
            </span>

            <h4>Other notifications</h4>

            <p>
              Records that do not match your crop or district
              are labelled separately and should not be treated
              as matching coverage.
            </p>
          </div>

          <span class="insurance-count">
            ${notifications.length} entries
          </span>

        </div>

        ${
          notifications.length
            ? `<div class="notification-list">
                 ${notifications.map(record =>
                   renderInsuranceOtherNotification(record, {
                     crop,
                     district
                   })
                 ).join("")}
               </div>`
            : `
              <div class="insurance-empty-state compact">

                <span>🔎</span>

                <h5>No additional notifications returned</h5>

                <p>
                  No other notification entries were returned
                  for these filters.
                </p>

              </div>
            `
        }

      </section>

      <section class="insurance-contact-card">

        <div class="insurance-contact-icon">📍</div>

        <div class="insurance-contact-content">

          <span class="section-eyebrow">
            LOCAL SUPPORT
          </span>

          <h4>${esc(contactName)}</h4>

          ${
            contactPhone
              ? `<p>
                   <strong>Phone:</strong>
                   <a href="tel:${esc(contactPhone)}">
                     ${esc(contactPhone)}
                   </a>
                 </p>`
              : ""
          }

          ${
            contactEmail
              ? `<p>
                   <strong>Email:</strong>
                   <a href="mailto:${esc(contactEmail)}">
                     ${esc(contactEmail)}
                   </a>
                 </p>`
              : ""
          }

          ${
            contactUrl
              ? `<p>
                   <strong>Official page:</strong>
                   <a
                     href="${esc(contactUrl)}"
                     target="_blank"
                     rel="noopener noreferrer"
                   >
                     Visit department page
                   </a>
                 </p>`
              : ""
          }

          ${
            !contactPhone &&
            !contactEmail &&
            !contactUrl
              ? `<p>
                   Contact your district Agriculture Department
                   for current notification details.
                 </p>`
              : ""
          }

        </div>

      </section>

      ${
        links.length
          ? `<section class="insurance-section-block insurance-official-links">

               <div class="insurance-section-heading">

                 <div>
                   <span class="section-eyebrow">
                     GOVERNMENT RESOURCES
                   </span>

                   <h4>Official insurance links</h4>
                 </div>

               </div>

               <ul>
                 ${links.map(link => {
                   const url = typeof link === "string"
                     ? link
                     : (
                         link?.url ||
                         link?.link ||
                         link?.source_url
                       );

                   const label = typeof link === "string"
                     ? link
                     : (
                         link?.title ||
                         link?.label ||
                         link?.name ||
                         url
                       );

                   if (!url) return "";

                   try {
                     const parsed = new URL(
                       url,
                       window.location.href
                     );

                     if (
                       !["http:", "https:"].includes(
                         parsed.protocol
                       )
                     ) {
                       return "";
                     }

                   } catch (_) {
                     return "";
                   }

                   return `
                     <li>
                       <a
                         href="${esc(url)}"
                         target="_blank"
                         rel="noopener noreferrer"
                       >
                         ${esc(label)}
                       </a>
                     </li>
                   `;
                 }).join("")}
               </ul>

             </section>`
          : ""
      }

      ${
        data.data_limitations
          ? `<p class="insurance-source-note">
               ${esc(
                 Array.isArray(data.data_limitations)
                   ? data.data_limitations.join(" ")
                   : data.data_limitations
               )}
             </p>`
          : ""
      }

      <p class="insurance-disclaimer">
        AgriNova provides information from available datasets.
        Historical notifications do not establish current eligibility.
        Always confirm the active season's notified crop, insurance
        company, area and enrolment deadline with the official portal
        or district Agriculture Department.
      </p>
    `;

    message(
      "insuranceStatus",
      data.message ||
      "Insurance notification lookup completed.",
      "success"
    );

  } catch (err) {
    const results = $("insuranceResults");

    if (results) {
      results.innerHTML = `
        <div class="insurance-empty-state insurance-error">

          <span>⚠️</span>

          <h5>Could not load insurance records</h5>

          <p>${esc(err.message)}</p>

          <small>
            Please check your connection and try again.
          </small>

        </div>
      `;
    }

    message(
      "insuranceStatus",
      err.message,
      "error"
    );

  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = "Check Notifications →";
    }
  }
}

/* =========================================================
   NAVIGATION + STARTUP
========================================================= */

function setupNavigation() {
  document.querySelectorAll(
    ".sidebar-nav a[href^='#']"
  ).forEach(link => {
    link.addEventListener("click", () => {
      document.querySelectorAll(
        ".sidebar-nav a"
      ).forEach(a => {
        a.classList.remove("active");
      });

      link.classList.add("active");
    });
  });
}

function initializePrivateDashboard() {
  if (!currentUser) return;

  loadSavedPlans();
  loadFinancialAdvisory();

  if (
    $("monthlyEntries") &&
    !$("monthlyEntries").children.length
  ) {
    monthCounter = 0;
    addMonthRow("Month 1");
  }
}

document.addEventListener("DOMContentLoaded", () => {

  // Authentication
  $("showLoginBtn")?.addEventListener(
    "click",
    () => setAuthTab("login")
  );

  $("showRegisterBtn")?.addEventListener(
    "click",
    () => setAuthTab("register")
  );

  $("loginForm")?.addEventListener(
    "submit",
    handleLogin
  );

  $("registerForm")?.addEventListener(
    "submit",
    handleRegister
  );

  $("logoutBtn")?.addEventListener(
    "click",
    handleLogout
  );

  // Financial planner
  $("planForm")?.addEventListener(
    "submit",
    submitFinancialPlan
  );

  // Seasonal planner
  $("seasonalForm")?.addEventListener(
    "submit",
    submitSeasonalPlan
  );

  $("addMonthBtn")?.addEventListener(
    "click",
    () => addMonthRow()
  );

  // Mandi price explorer
  $("loadMarketPricesBtn")?.addEventListener(
    "click",
    () => {
      marketPage = 0;
      loadMarketPrices();
    }
  );

  $("resetMarketFiltersBtn")?.addEventListener(
    "click",
    () => {
      [
        "marketStateFilter",
        "marketDistrictFilter",
        "marketNameFilter",
        "marketCommodityFilter"
      ].forEach(id => {
        if ($(id)) $(id).value = "";
      });

      marketPage = 0;
      loadMarketPrices();
    }
  );

  $("marketPrevBtn")?.addEventListener(
    "click",
    () => {
      if (marketPage > 0) {
        marketPage--;
        loadMarketPrices();
      }
    }
  );

  $("marketNextBtn")?.addEventListener(
    "click",
    () => {
      marketPage++;
      loadMarketPrices();
    }
  );

  $("marketStateFilter")?.addEventListener(
    "change",
    () => {
      marketPage = 0;
    }
  );

  // Market comparison
  $("compareMarketBtn")?.addEventListener(
    "click",
    loadMarketComparison
  );

  // Navigation
  setupNavigation();

  // Initial data loading
  loadMarketFilters().then(loadMarketPrices);

  initializeInsuranceExplorer();

  bootstrapAuth();
});
