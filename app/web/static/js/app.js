const state = {
    token: localStorage.getItem("fb_token") || "",
    user: null,
    overview: null,
    transactions: [],
    yearly: null,
    budgets: [],
    charts: {},
    year: new Date().getFullYear(),
    month: new Date().getMonth() + 1,
};

function parseUtcDate(isoStr) {
    if (!isoStr) return new Date();
    // Парсимо рядок як локальний час без зсуву в UTC
    const cleanStr = isoStr.trim().replace(" ", "T").replace(/Z$/i, "");
    return new Date(cleanStr);
}

function toLocalInputIso(isoStr) {
    const d = parseUtcDate(isoStr);
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const fmt = (n, cur = "UAH") =>
    new Intl.NumberFormat("uk-UA", {
        minimumFractionDigits: 0,
        maximumFractionDigits: 2,
    }).format(Number(n || 0)) +
    " " +
    cur;

function switchAuthTab(mode) {
    document.getElementById("auth-error").classList.add("hidden");
    document
        .getElementById("tab-login-btn")
        .classList.toggle("active", mode === "login");
    document
        .getElementById("tab-reg-btn")
        .classList.toggle("active", mode === "register");
    document
        .getElementById("login-form")
        .classList.toggle("hidden", mode !== "login");
    document
        .getElementById("register-form")
        .classList.toggle("hidden", mode !== "register");
}

function showAuthError(msg) {
    const el = document.getElementById("auth-error");
    el.textContent = msg;
    el.classList.remove("hidden");
}

async function api(url, opts = {}) {
    const headers = {
        "Content-Type": "application/json",
        ...(opts.headers || {}),
    };
    if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
    const res = await fetch(url, { ...opts, headers });
    if (res.status === 401) {
        logout();
        throw new Error("Сесія завершена. Увійдіть знову.");
    }
    if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `Помилка запиту (${res.status})`);
    }
    return res.json();
}

async function handleLogin(e) {
    e.preventDefault();
    try {
        const data = await api("/api/auth/login", {
            method: "POST",
            body: JSON.stringify({
                email: document.getElementById("login-email").value,
                password: document.getElementById("login-password").value,
            }),
        });
        state.token = data.access_token;
        localStorage.setItem("fb_token", state.token);
        await initApp();
    } catch (err) {
        showAuthError(err.message);
    }
}

async function handleRegister(e) {
    e.preventDefault();
    const tgVal = document.getElementById("reg-tg").value.trim();
    try {
        const data = await api("/api/auth/register", {
            method: "POST",
            body: JSON.stringify({
                name: document.getElementById("reg-name").value,
                email: document.getElementById("reg-email").value,
                password: document.getElementById("reg-password").value,
                invite_code: document.getElementById("reg-invite").value,
                telegram_id: tgVal ? Number(tgVal) : null,
            }),
        });
        state.token = data.access_token;
        localStorage.setItem("fb_token", state.token);
        await initApp();
    } catch (err) {
        showAuthError(err.message);
    }
}

function logout() {
    state.token = "";
    localStorage.removeItem("fb_token");
    document.getElementById("app-shell").classList.add("hidden");
    document.getElementById("auth-screen").classList.remove("hidden");
}

function switchTab(tab) {
    if (tab === "accounts") closeAccountDetail();
    const titles = {
        overview: "Огляд",
        accounts: "Рахунки та картки",
        transactions: "Історія операцій",
        categories: "Категорії витрат і доходів",
        analytics: "Аналітика та динаміка",
        planning: "Планування та цілі",
        projects: "Проєкти (P&L та ROI)",
        currencies: "Курси валют до UAH",
        users: "Користувачі та доступ до бота",
    };
    document.getElementById("page-title").textContent = titles[tab] || "Огляд";
    document
        .querySelectorAll("main > section")
        .forEach((s) => s.classList.add("hidden"));
    document.getElementById(`tab-${tab}`).classList.remove("hidden");
    document
        .querySelectorAll("[data-tab]")
        .forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    if (tab === "projects") {
        loadProjectsTab();
    }
    if (tab === "currencies") {
        loadCurrenciesTab();
    }
    if (tab === "analytics") {
        loadAnalyticsTab();
    }
    if (tab === "users") {
        loadUsersTab();
    }
}

const UK_MONTHS = [
    "Січень",
    "Лютий",
    "Березень",
    "Квітень",
    "Травень",
    "Червень",
    "Липень",
    "Серпень",
    "Вересень",
    "Жовтень",
    "Листопад",
    "Грудень",
];

function updatePeriodLabel() {
    const el = document.getElementById("period-label");
    if (el) el.textContent = `${UK_MONTHS[state.month - 1]} ${state.year}`;
}

async function shiftMonth(delta) {
    let m = state.month + delta;
    let y = state.year;
    if (m < 1) {
        m = 12;
        y -= 1;
    }
    if (m > 12) {
        m = 1;
        y += 1;
    }
    state.month = m;
    state.year = y;
    updatePeriodLabel();
    await reloadAllData();
}

async function initApp() {
    if (!state.token) return;
    updatePeriodLabel();

    document.getElementById("auth-screen").classList.add("hidden");
    document.getElementById("app-shell").classList.remove("hidden");
    try {
        await reloadAllData();
    } catch (err) {
        console.error("Помилка завантаження даних:", err);
        alert("Помилка завантаження кабінету: " + err.message);
    }
}

async function reloadAllData() {
    const lastDay = new Date(state.year, state.month, 0).getDate();
    const dateFrom = `${state.year}-${String(state.month).padStart(2, "0")}-01`;
    const dateTo = `${state.year}-${String(state.month).padStart(2, "0")}-${String(lastDay).padStart(2, "0")}`;

    const [overview, me, txs, budgets] = await Promise.all([
        api(`/api/dashboard/overview?year=${state.year}&month=${state.month}`),
        api("/api/auth/me"),
        api(
            `/api/analytics/transactions?date_from=${dateFrom}&date_to=${dateTo}`,
        ),
        api(`/api/analytics/budgets?year=${state.year}&month=${state.month}`),
    ]);

    state.overview = overview;
    state.user = { ...overview.user, ...me };
    state.transactions = txs;
    state.budgets = budgets;

    const isAdmin = String(state.user?.role || "").toLowerCase() === "admin";
    document
        .getElementById("nav-users-btn")
        ?.classList.toggle("hidden", !isAdmin);
    document
        .getElementById("bottom-users-btn")
        ?.classList.toggle("hidden", !isAdmin);

    document.getElementById("sidebar-user-name").textContent = state.user.name;
    document.getElementById("sidebar-avatar").textContent = (state.user.name ||
        "U")[0].toUpperCase();

    renderOverview();
    renderAccountsTab();
    renderTransactionsTab();
    await loadAnalyticsTab();
    renderPlanningTab();
    renderCategoriesTab();
    await loadProjectsTab();
}

function renderOverview() {
    const cap = state.overview.capital;
    const monthExp = state.transactions
        .filter((t) => t.type === "expense")
        .reduce((acc, t) => acc + t.base_currency_amount, 0);
    const monthInc = state.transactions
        .filter((t) => t.type === "income")
        .reduce((acc, t) => acc + t.base_currency_amount, 0);

    document.getElementById("kpi-grid").innerHTML = `
                <div class="card"><div class="kpi-label">Чистий капітал</div><div class="kpi-value">${fmt(cap.total_net_worth_uah)}</div></div>
                <div class="card"><div class="kpi-label">Вільні кошти</div><div class="kpi-value">${fmt(cap.own_free_funds_uah)}</div></div>
                <div class="card"><div class="kpi-label">Доходи за місяць</div><div class="kpi-value" style="color:var(--green)">+${fmt(monthInc)}</div></div>
                <div class="card"><div class="kpi-label">Витрати за місяць</div><div class="kpi-value" style="color:var(--red)">-${fmt(monthExp)}</div></div>
              `;

    renderDailyChart();
    renderCategoryChart();

    const recent = state.transactions.slice(0, 7);
    document.getElementById("recent-tx-list").innerHTML = recent.length
        ? recent.map(txRowHtml).join("")
        : '<p style="color:var(--muted);font-size:14px;">За цей місяць операцій ще немає.</p>';
}

function txRowHtml(tx) {
    const catMap = Object.fromEntries(
        (state.overview?.categories || []).map((c) => [c.id, c]),
    );
    const itemsList = tx.items || [];
    const isSplit = itemsList.length > 1;
    const firstItem = itemsList[0];
    const cat = firstItem ? catMap[firstItem.category_id] : null;
    const isInc = tx.type === "income";
    const isTrf = tx.type === "transfer";

    const parentCat = cat?.parent_id ? catMap[cat.parent_id] : null;
    const fullCatName = cat
        ? parentCat
            ? `${parentCat.name} → ${cat.name}`
            : cat.name
        : "Без категорії";
    const catLabel = isSplit
        ? `Груповий чек (${itemsList.length} поз.)`
        : fullCatName;

    const iconLabel = isSplit
        ? "🧾"
        : cat?.icon || (isTrf ? "⇄" : isInc ? "↓" : "↑");

    const title =
        tx.merchant ||
        tx.comment ||
        (isSplit ? "Груповий чек" : cat?.name) ||
        (isTrf ? "Переказ між рахунками" : "Операція");
    const sign = isInc ? "+" : isTrf ? "⇄ " : "-";
    const dt = parseUtcDate(tx.created_at);
    const dateStr = dt.toLocaleDateString("uk-UA", {
        day: "2-digit",
        month: "short",
    });

    return `
        <div class="tx-row">
          <div class="tx-left">
            <div class="tx-icon">${iconLabel}</div>
            <div style="min-width:0;">
              <div class="tx-title">${title}</div>
              <div class="tx-sub">${catLabel} • ${tx.account_name} • ${tx.user_name} • ${dateStr}</div>
            </div>
          </div>
          <div class="tx-amount ${isInc ? "amt-in" : "amt-out"}">${sign}${fmt(tx.amount_from, tx.currency)}</div>
        </div>
      `;
}

function drawChart(id, config) {
    if (state.charts[id]) state.charts[id].destroy();
    const ctx = document.getElementById(id)?.getContext("2d");
    if (ctx) state.charts[id] = new Chart(ctx, config);
}

function renderDailyChart() {
    const days = state.overview.daily_expenses || [];
    drawChart("dailyChart", {
        type: "line",
        data: {
            labels: days.map((d) => d.label),
            datasets: [
                {
                    label: "Витрати (UAH)",
                    data: days.map((d) => d.amount),
                    borderColor: "#0066FF",
                    backgroundColor: "rgba(0, 102, 255, 0.08)",
                    fill: true,
                    tension: 0.35,
                    pointRadius: 2,
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { display: false } },
        },
    });
}

function renderCategoryChart() {
    const catMap = Object.fromEntries(
        (state.overview?.categories || []).map((c) => [c.id, c.name]),
    );
    const totals = {};
    state.transactions
        .filter((t) => t.type === "expense")
        .forEach((tx) => {
            (tx.items || []).forEach((it) => {
                const name = catMap[it.category_id] || "Інше";
                totals[name] = (totals[name] || 0) + Number(it.price || 0);
            });
        });
    const labels = Object.keys(totals);
    const values = Object.values(totals);
    drawChart("categoryChart", {
        type: "doughnut",
        data: {
            labels: labels.length ? labels : ["Немає витрат"],
            datasets: [
                {
                    data: values.length ? values : Array.of(1),
                    backgroundColor: values.length
                        ? [
                              "#0066FF",
                              "#10B981",
                              "#F59E0B",
                              "#EF4444",
                              "#8B5CF6",
                              "#EC4899",
                              "#14B8A6",
                          ]
                        : ["#E5E7EB"],
                    borderWidth: 0,
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: "68%",
        },
    });
}

function renderAccountsTab() {
    const all = state.overview.accounts || [];
    const groups = [
        {
            key: "cash",
            title: "💵 Готівкові кошти",
            items: all.filter((a) => a.type === "cash"),
        },
        {
            key: "noncash",
            title: "💳 Безготівкові рахунки та депозити",
            items: all.filter((a) => a.type === "card" || a.type === "deposit"),
        },
        {
            key: "assets",
            title: "🏠 Необоротні активи (нерухомість, авто, майно)",
            items: all.filter((a) => a.type === "asset"),
        },
        {
            key: "debts",
            title: "🤝 Борги (Нам винні та Ми винні)",
            items: all.filter((a) => a.type === "debt"),
        },
    ];

    document.getElementById("accounts-sections").innerHTML = groups
        .map((g) => {
            const groupSumUah = g.items.reduce(
                (sum, a) => sum + Number(a.balance_uah ?? a.balance ?? 0),
                0,
            );
            const sumColor =
                g.key === "debts"
                    ? groupSumUah >= 0
                        ? "var(--green)"
                        : "var(--red)"
                    : "var(--text)";
            const sumPrefix =
                g.key === "debts" && groupSumUah !== 0
                    ? groupSumUah > 0
                        ? "Сальдо: +"
                        : "Сальдо: "
                    : "Разом: ";

            const rowsHtml = g.items.length
                ? g.items
                      .map((a) => {
                          const isDebt = a.type === "debt";
                          const debtBadge = isDebt
                              ? a.balance >= 0
                                  ? '<span class="badge badge-green">Нам винні</span>'
                                  : '<span class="badge badge-red">Ми винні</span>'
                              : "";
                          const privBadge = a.is_private
                              ? '<span class="badge badge-blue">Приватний</span>'
                              : "";
                          const dueText = a.due_date
                              ? ` • Повернути до ${new Date(a.due_date).toLocaleDateString("uk-UA")}`
                              : "";
                          const balColor = isDebt
                              ? a.balance >= 0
                                  ? "var(--green)"
                                  : "var(--red)"
                              : "var(--text)";
                          const uahHint =
                              a.currency !== "UAH"
                                  ? ` <span style="font-size:12px;color:var(--muted);font-weight:400;">(≈ ${fmt(Math.abs(a.balance_uah), "UAH")})</span>`
                                  : "";

                          return `
                <div class="acc-wide-row" onclick="openAccountDetails(${a.id})">
                  <div class="acc-wide-info">
                    <div class="tx-icon">${g.key === "cash" ? "💵" : g.key === "noncash" ? "💳" : g.key === "assets" ? "🏠" : "🤝"}</div>
                    <div style="min-width:0;">
                      <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                        <span style="font-weight:600; font-size:15px;">${a.name}</span>
                        ${debtBadge} ${privBadge}
                      </div>
                      <div class="tx-sub">${a.currency}${dueText} • Натисніть для перегляду таблиці операцій</div>
                    </div>
                  </div>
                  <div class="acc-wide-right">
                    <div style="font-weight:700; font-size:16px; color:${balColor};">${fmt(Math.abs(a.balance), a.currency)}${uahHint}</div>
                    <div style="display:flex; gap:6px;" onclick="event.stopPropagation()">
                    ${isDebt ? `<button class="btn btn-primary btn-sm" title="Погасити повністю або частково" onclick="openRepayDebtModal(${a.id})">💸 Погасити</button>` : ""}
                      <button class="btn btn-ghost btn-sm" title="Редагувати" onclick="openEditAccountModal(${a.id})">✏️</button>
                      <button class="btn btn-danger btn-sm" title="Видалити / Архівація" onclick="deleteAccountItem(${a.id}, '${a.name.replace(/'/g, "\\'")}')">🗑️</button>
                    </div>
                  </div>
                </div>
              `;
                      })
                      .join("")
                : '<p style="color:var(--muted); font-size:13px; padding:10px 4px;">У цьому розділі ще немає записів.</p>';

            return `
          <div class="acc-group">
            <div class="acc-group-head">
              <div style="display:flex; align-items:center; gap:10px;">
                <h3 style="font-size:16px; font-weight:700;">${g.title}</h3>
                <span style="font-size:13px; color:var(--muted);">(${g.items.length})</span>
              </div>
              <div style="font-weight:700; font-size:15px; color:${sumColor};">${sumPrefix}${fmt(groupSumUah, "UAH")}</div>
            </div>
            <div>${rowsHtml}</div>
          </div>
        `;
        })
        .join("");
}

function closeAccountDetail() {
    state.activeAccountId = null;
    document.getElementById("account-detail-view").classList.add("hidden");
    document.getElementById("accounts-list-view").classList.remove("hidden");
}

async function openAccountDetails(accId) {
    state.activeAccountId = accId;
    document.getElementById("accounts-list-view").classList.add("hidden");
    document.getElementById("account-detail-view").classList.remove("hidden");

    const acc = (state.overview.accounts || []).find((a) => a.id === accId);
    if (acc) {
        document.getElementById("detail-acc-title").textContent =
            `${acc.name} (${acc.currency})`;
        document.getElementById("detail-acc-balance").textContent =
            `Поточний баланс: ${fmt(acc.balance, acc.currency)}`;
    }
    document.getElementById("detail-transfer-btn").onclick = () =>
        openAccountTransferModal(accId);
    document.getElementById("detail-adjust-btn").onclick = () =>
        openAdjustBalanceModal(accId);
    document.getElementById("detail-new-tx-btn").onclick = () =>
        openTxModal(accId);

    const tbody = document.getElementById("detail-tx-tbody");
    tbody.innerHTML =
        '<tr><td colspan="8" style="padding: 20px; text-align: center; color: var(--muted);">Завантаження транзакцій...</td></tr>';

    try {
        const data = await api(
            `/api/dashboard/accounts/${accId}/transactions?limit=100`,
        );
        state.activeAccountTxs = data.transactions || [];

        if (!state.activeAccountTxs.length) {
            tbody.innerHTML =
                '<tr><td colspan="8" style="padding: 24px; text-align: center; color: var(--muted);">За цим рахунком ще немає транзакцій.</td></tr>';
            return;
        }

        const sourceBadge = {
            bot: "🤖 Бот",
            web: "🌐 Веб",
        };

        const projMap = Object.fromEntries(
            (state.overview?.projects || []).map((p) => [p.id, p.name]),
        );

        let runningBal = acc ? Number(acc.balance) : 0;

        tbody.innerHTML = state.activeAccountTxs
            .map((tx) => {
                const balAfterTx = runningBal;
                const isIn = tx.direction === "in";
                const amtNum = Number(tx.amount || 0);

                runningBal = isIn ? runningBal - amtNum : runningBal + amtNum;

                const sign = isIn ? "+" : "-";
                const d = parseUtcDate(tx.created_at);
                const dateStr = d.toLocaleDateString("uk-UA", {
                    day: "2-digit",
                    month: "2-digit",
                    year: "numeric",
                });
                const timeStr = d.toLocaleTimeString("uk-UA", {
                    hour: "2-digit",
                    minute: "2-digit",
                });
                const desc = [tx.merchant, tx.comment]
                    .filter(Boolean)
                    .join(" — ");
                const projName = tx.project_id ? projMap[tx.project_id] : null;
                const projCell = projName
                    ? `<span class="badge badge-blue">📁 ${projName}</span>`
                    : `<span style="color: var(--muted);">—</span>`;

                return `
                    <tr style="border-bottom: 1px solid var(--border);">
                      <td style="padding: 12px 10px; white-space: nowrap;">
                        <div style="font-weight: 500;">${dateStr}</div>
                        <div style="font-size: 11px; color: var(--muted);">${timeStr}</div>
                      </td>
                      <td style="padding: 12px 10px; max-width: 260px;">
                        <div style="display: inline-flex; align-items: center; gap: 6px; font-weight: 600;">
                          <span>${tx.category_icon || "•"}</span><span>${tx.category_name}</span>
                        </div>
                        ${desc ? `<div style="font-size: 12px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${desc}">${desc}</div>` : ""}
                      </td>
                      <td style="padding: 12px 10px; text-align: right; font-weight: 700; white-space: nowrap;" class="${isIn ? "amt-in" : "amt-out"}">
                        ${sign}${fmt(tx.amount, tx.currency)}
                      </td>
                      <td style="padding: 12px 10px; font-size: 13px; white-space: nowrap;">
                        ${tx.user_name}
                      </td>
                      <td style="padding: 12px 10px; font-size: 13px; white-space: nowrap;">
                        ${projCell}
                      </td>
                      <td style="padding: 12px 10px; font-size: 12px; color: var(--muted); white-space: nowrap;">
                        ${sourceBadge[tx.source] || tx.source}
                      </td>
                      <td style="padding: 12px 10px; text-align: right; font-size: 13px; color: var(--muted); white-space: nowrap;">
                        ${fmt(balAfterTx, tx.currency)}
                      </td>
                      <td style="padding: 12px 10px; text-align: right; white-space: nowrap;">
                        ${tx.type !== "transfer" && tx.type !== "adjustment" ? `<button class="btn btn-ghost btn-sm" title="Перемістити на інший рахунок" onclick="openMoveTxModal(${tx.id})">↗️</button>` : ""}
                        <button class="btn btn-ghost btn-sm" title="Редагувати" onclick="openEditTxModal(${tx.id})">✏️</button>
                        <button class="btn btn-danger btn-sm" title="Видалити" onclick="deleteAccountTx(${tx.id})">🗑️</button>
                      </td>
                    </tr>
                `;
            })
            .join("");
    } catch (err) {
        tbody.innerHTML = `<tr><td colspan="8" style="padding: 20px; text-align: center; color: var(--danger);">${err.message}</td></tr>`;
    }
}

function openMoveTxModal(txId) {
    const tx = (state.activeAccountTxs || []).find((t) => t.id === txId);
    if (!tx) return;

    const targetOpts = (state.overview.accounts || [])
        .filter(
            (a) =>
                a.id !== state.activeAccountId &&
                a.type !== "asset" &&
                a.type !== "debt",
        )
        .map(
            (a) => `<option value="${a.id}">${a.name} (${a.currency})</option>`,
        )
        .join("");

    if (!targetOpts) {
        return alert("Немає інших рахунків для переміщення операції.");
    }

    openModal(`
    <div class="card-header">
      <h3 style="font-size:18px;font-weight:700;">↗️ Переміщення операції</h3>
      <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
    </div>
    <form onsubmit="submitMoveTx(event, ${tx.id})">
      <p style="font-size:13px; color:var(--muted); margin-bottom:14px;">
        Операція <b>${tx.category_name}</b> на суму <b>${fmt(tx.amount, tx.currency)}</b> буде перенесена на обраний рахунок із автоматичним перерахунком балансів обох рахунків.
      </p>
      <div class="field">
        <label>Цільовий рахунок</label>
        <select id="move-target-acc" class="input" required>${targetOpts}</select>
      </div>
      <button type="submit" class="btn btn-primary btn-full">Перемістити</button>
    </form>
  `);
}

function openAdjustBalanceModal(accId) {
    const acc = (state.overview.accounts || []).find((a) => a.id === accId);
    if (!acc) return;

    openModal(`
    <div class="card-header">
      <h3 style="font-size:18px;font-weight:700;">⚖️ Зміна балансу: ${acc.name}</h3>
      <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
    </div>
    <form onsubmit="submitAdjustBalance(event, ${acc.id})">
      <p style="font-size:13px; color:var(--muted); margin-bottom:14px;">
        Поточний баланс: <b>${fmt(acc.balance, acc.currency)}</b>. Вкажіть фактичний залишок — система створить коригуючу операцію на різницю.
      </p>
      <div class="field">
        <label>Новий фактичний баланс (${acc.currency})</label>
        <input type="number" step="0.01" id="adj-new-bal" class="input" value="${acc.balance}" required />
      </div>
      <div class="field">
        <label>Причина коригування (необов'язково)</label>
        <input type="text" id="adj-comment" class="input" placeholder="Звірка виписки, перерахунок готівки..." />
      </div>
      <button type="submit" class="btn btn-primary btn-full">Зберегти новий баланс</button>
    </form>
  `);
}

async function submitAdjustBalance(e, accId) {
    e.preventDefault();
    try {
        await api(`/api/dashboard/accounts/${accId}/adjust`, {
            method: "POST",
            body: JSON.stringify({
                new_balance: Number(
                    document.getElementById("adj-new-bal").value,
                ),
                comment:
                    document.getElementById("adj-comment").value.trim() || null,
            }),
        });
        closeModal();
        await reloadAllData();
        await openAccountDetails(accId);
    } catch (err) {
        alert(err.message);
    }
}

function openAccountTransferModal(currentAccId) {
    const allAccs = state.overview.accounts || [];
    const currentAcc = allAccs.find((a) => a.id === currentAccId);
    const otherAccs = allAccs.filter(
        (a) => a.id !== currentAccId && a.type !== "asset",
    );
    if (!currentAcc || !otherAccs.length) {
        return alert("Немає інших рахунків для виконання переказу.");
    }

    const otherOpts = otherAccs
        .map(
            (a) =>
                `<option value="${a.id}" data-cur="${a.currency}">${a.name} (${a.currency})</option>`,
        )
        .join("");

    openModal(`
    <div class="card-header">
      <h3 style="font-size:18px;font-weight:700;">⇄ Переказ по рахунку «${currentAcc.name}»</h3>
      <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
    </div>
    <form onsubmit="submitAccountTransfer(event, ${currentAcc.id})">
      <div class="field">
        <label>Напрямок переказу</label>
        <select id="trf-dir" class="input" onchange="updateTransferCurrencyUI(${currentAcc.id})">
          <option value="out">З поточного рахунку (${currentAcc.name}) → на інший</option>
          <option value="in">З іншого рахунку → на поточний (${currentAcc.name})</option>
        </select>
      </div>
      <div class="field">
        <label id="trf-other-label">Рахунок отримання</label>
        <select id="trf-other-acc" class="input" onchange="updateTransferCurrencyUI(${currentAcc.id})">${otherOpts}</select>
      </div>
      <div class="field">
        <label id="trf-amt-label">Сума списання (${currentAcc.currency})</label>
        <input type="number" step="0.01" min="0.01" id="trf-amount" class="input" required oninput="recalcTransferTarget()" />
      </div>
      <div id="trf-fx-wrap" class="hidden" style="background:var(--bg); padding:12px; border-radius:12px; margin-bottom:14px;">
        <div class="field" style="margin-bottom:8px;">
          <label id="trf-rate-label">Курс обміну</label>
          <input type="number" step="0.0001" min="0.0001" id="trf-rate" class="input" value="1" oninput="recalcTransferTarget()" />
        </div>
        <div style="font-size:13px; color:var(--muted);">
          Сума зарахування: <b id="trf-target-preview" style="color:var(--text);">0.00</b>
        </div>
      </div>
      <div class="field">
        <label>Дата та час</label>
        <input type="datetime-local" id="trf-date" class="input" value="${getLocalDateTimeNow()}" required />
      </div>
      <div class="field">
        <label>Коментар (необов'язково)</label>
        <input type="text" id="trf-comment" class="input" placeholder="Обмін валют, поповнення картки..." />
      </div>
      <button type="submit" class="btn btn-primary btn-full">Виконати переказ</button>
    </form>
  `);
    updateTransferCurrencyUI(currentAcc.id);
}

async function submitAccountTransfer(e, currentAccId) {
    e.preventDefault();
    const dir = document.getElementById("trf-dir").value;
    const otherId = Number(document.getElementById("trf-other-acc").value);
    const fromId = dir === "out" ? currentAccId : otherId;
    const toId = dir === "out" ? otherId : currentAccId;

    const allAccs = state.overview.accounts || [];
    const fromAcc = allAccs.find((a) => a.id === fromId);
    const toAcc = allAccs.find((a) => a.id === toId);

    const amountFrom = Number(document.getElementById("trf-amount").value);
    const rate = Number(document.getElementById("trf-rate").value || 1);
    const amountTo =
        fromAcc.currency !== toAcc.currency
            ? Math.round(amountFrom * rate * 100) / 100
            : amountFrom;
    const dtVal = document.getElementById("trf-date").value;

    try {
        await api("/api/dashboard/transactions", {
            method: "POST",
            body: JSON.stringify({
                tx_type: "transfer",
                account_id: fromId,
                to_account_id: toId,
                amount_from: amountFrom,
                amount_to: amountTo,
                comment:
                    document.getElementById("trf-comment").value.trim() || null,
                created_at: dtVal
                    ? dtVal.length === 16
                        ? `${dtVal}:00`
                        : dtVal
                    : null,
            }),
        });
        closeModal();
        await reloadAllData();
        await openAccountDetails(currentAccId);
    } catch (err) {
        alert(err.message);
    }
}

function updateTransferCurrencyUI(currentAccId) {
    const allAccs = state.overview.accounts || [];
    const currentAcc = allAccs.find((a) => a.id === currentAccId);
    const otherSelect = document.getElementById("trf-other-acc");
    const otherAcc = allAccs.find((a) => a.id === Number(otherSelect.value));
    const dir = document.getElementById("trf-dir").value;

    const fromAcc = dir === "out" ? currentAcc : otherAcc;
    const toAcc = dir === "out" ? otherAcc : currentAcc;

    document.getElementById("trf-other-label").textContent =
        dir === "out" ? "Рахунок отримання" : "Рахунок списання";
    document.getElementById("trf-amt-label").textContent =
        `Сума списання (${fromAcc.currency})`;

    const isMultiCurrency = fromAcc.currency !== toAcc.currency;
    const fxWrap = document.getElementById("trf-fx-wrap");
    fxWrap.classList.toggle("hidden", !isMultiCurrency);

    if (isMultiCurrency) {
        document.getElementById("trf-rate-label").textContent =
            `Курс (скільки ${toAcc.currency} за 1 ${fromAcc.currency})`;
    }
    recalcTransferTarget();
}

function recalcTransferTarget() {
    const amt = Number(document.getElementById("trf-amount")?.value || 0);
    const rate = Number(document.getElementById("trf-rate")?.value || 1);
    const dir = document.getElementById("trf-dir")?.value;
    const allAccs = state.overview.accounts || [];
    const currentAcc = allAccs.find((a) => a.id === state.activeAccountId);
    const otherAcc = allAccs.find(
        (a) => a.id === Number(document.getElementById("trf-other-acc")?.value),
    );
    const toAcc = dir === "out" ? otherAcc : currentAcc;

    const targetAmt = Math.round(amt * rate * 100) / 100;
    const preview = document.getElementById("trf-target-preview");
    if (preview && toAcc) {
        preview.textContent = fmt(targetAmt, toAcc.currency);
    }
}

let isEditSplitMode = false;

function openEditTxModal(txId) {
    const tx = (state.activeAccountTxs || []).find((t) => t.id === txId);
    if (!tx) return;

    isEditSplitMode = Boolean(tx.is_split || (tx.items && tx.items.length > 1));
    const catOpts = (state.overview.categories || [])
        .map(
            (c) =>
                `<option value="${c.id}" ${c.id === tx.category_id ? "selected" : ""}>${c.icon || ""} ${c.name}</option>`,
        )
        .join("");
    const dtLocal = tx?.created_at
        ? toLocalInputIso(tx.created_at)
        : toLocalInputIso(null);

    const singleHtml = `
        <div class="field"><label>Сума (${tx.currency})</label><input type="number" step="0.01" min="0.01" id="edit-tx-amt" class="input" value="${tx.raw_amount_from}" required /></div>
        <div class="field"><label>Категорія</label><select id="edit-tx-cat" class="input">${catOpts}</select></div>
        <div class="field"><label>Проєкт (необов'язково)</label><select id="edit-tx-project" class="input">${buildProjectOptionsHtml(tx.project_id ?? null, true)}</select></div>
      `;

    const splitHtml = `
        <div style="background:var(--bg); padding:12px; border-radius:14px; margin-bottom:14px;">
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
            <span style="font-size:13px; font-weight:600;">🧾 Позиції групового чека</span>
            <button type="button" class="btn btn-ghost btn-sm" onclick="addEditSplitRow()">+ Додати позицію</button>
          </div>
          <div id="edit-split-rows-container" style="display:flex; flex-direction:column; gap:8px;"></div>
          <div style="display:flex; justify-content:space-between; align-items:center; margin-top:12px; padding-top:10px; border-top:1px solid var(--border); font-weight:700; font-size:15px;">
            <span>Разом по чеку (${tx.currency}):</span>
            <span id="edit-split-total-label">0.00</span>
          </div>
        </div>
      `;

    openModal(`
        <div class="card-header">
          <h3 style="font-size:18px;font-weight:700;">${isEditSplitMode ? "Редагування групового чека" : "Редагування операції"}</h3>
          <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
        </div>
        <form onsubmit="submitEditTx(event, ${tx.id})">
          ${isEditSplitMode ? splitHtml : singleHtml}
          <div class="field"><label>Магазин / Отримувач</label><input type="text" id="edit-tx-merch" class="input" value="${(tx.merchant || "").replace(/"/g, "&quot;")}" /></div>
          <div class="field"><label>Коментар</label><input type="text" id="edit-tx-comm" class="input" value="${(tx.comment || "").replace(/"/g, "&quot;")}" /></div>
          <div class="field"><label>Дата і час</label><input type="datetime-local" id="edit-tx-date" class="input" value="${dtLocal}" /></div>
          <button type="submit" class="btn btn-primary btn-full">Зберегти зміни</button>
        </form>
      `);

    if (isEditSplitMode) {
        (tx.items || []).forEach((it) =>
            addEditSplitRow(it.category_id, it.price),
        );
        recalcEditSplitTotal();
    }
}

async function submitMoveTx(e, txId) {
    e.preventDefault();
    try {
        await api(`/api/dashboard/transactions/${txId}/move`, {
            method: "POST",
            body: JSON.stringify({
                target_account_id: Number(
                    document.getElementById("move-target-acc").value,
                ),
            }),
        });
        closeModal();
        await reloadAllData();
        if (state.activeAccountId)
            await openAccountDetails(state.activeAccountId);
    } catch (err) {
        alert(err.message);
    }
}

function addEditSplitRow(selectedCatId = null, priceVal = "") {
    const catOpts = (state.overview.categories || [])
        .map(
            (c) =>
                `<option value="${c.id}" ${c.id === selectedCatId ? "selected" : ""}>${c.icon || ""} ${c.name}</option>`,
        )
        .join("");
    const row = document.createElement("div");
    row.className = "edit-split-row";
    row.style.cssText =
        "display:grid; grid-template-columns: 1fr 110px 32px; gap:8px; align-items:center;";
    row.innerHTML = `
        <select class="input edit-split-cat" style="padding:8px 10px; font-size:13px;">${catOpts}</select>
        <input type="number" step="0.01" min="0.01" class="input edit-split-price" placeholder="Сума" value="${priceVal}" required style="padding:8px 10px; font-size:13px;" oninput="recalcEditSplitTotal()" />
        <button type="button" class="btn btn-danger btn-sm" style="padding:6px;" onclick="this.parentElement.remove(); recalcEditSplitTotal();">✕</button>
      `;
    document.getElementById("edit-split-rows-container").appendChild(row);
}

function recalcEditSplitTotal() {
    const prices = [...document.querySelectorAll(".edit-split-price")].map(
        (el) => Number(el.value || 0),
    );
    const sum = prices.reduce((a, b) => a + b, 0);
    const label = document.getElementById("edit-split-total-label");
    if (label) label.textContent = sum.toFixed(2);
}

async function submitEditTx(e, txId) {
    e.preventDefault();
    const dtVal = document.getElementById("edit-tx-date").value;
    const projVal = document.getElementById("edit-tx-project")?.value;
    const payload = {
        amount_from: 0,
        category_id: null,
        merchant: document.getElementById("edit-tx-merch").value.trim() || null,
        comment: document.getElementById("edit-tx-comm").value.trim() || null,
        created_at: dtVal
            ? dtVal.length === 16
                ? `${dtVal}:00`
                : dtVal
            : null,

        items: null,
        project_id: projVal ? Number(projVal) : null,
    };

    if (isEditSplitMode) {
        const rows = [...document.querySelectorAll(".edit-split-row")];
        if (!rows.length)
            return alert("У груповому чеку має бути хоча б одна позиція.");
        payload.items = rows.map((r) => ({
            category_id: Number(r.querySelector(".edit-split-cat").value),
            price: Number(r.querySelector(".edit-split-price").value),
        }));
        payload.amount_from = payload.items.reduce((s, i) => s + i.price, 0);
    } else {
        payload.amount_from = Number(
            document.getElementById("edit-tx-amt").value,
        );
        payload.category_id =
            Number(document.getElementById("edit-tx-cat").value) || null;
    }

    try {
        await api(`/api/dashboard/transactions/${txId}`, {
            method: "PATCH",
            body: JSON.stringify(payload),
        });
        closeModal();
        await reloadAllData();
        if (state.activeAccountId)
            await openAccountDetails(state.activeAccountId);
    } catch (err) {
        alert(err.message);
    }
}

async function deleteAccountTx(txId) {
    if (
        !confirm(
            "Видалити цю операцію? Баланс рахунку буде автоматично перераховано.",
        )
    )
        return;
    try {
        await api(`/api/dashboard/transactions/${txId}`, {
            method: "DELETE",
        });
        await reloadAllData();
        if (state.activeAccountId)
            await openAccountDetails(state.activeAccountId);
    } catch (err) {
        alert(err.message);
    }
}

function renderTransactionsTab() {
    const accSelect = document.getElementById("tx-filter-account");
    if (accSelect.options.length <= 1 && state.overview?.accounts) {
        accSelect.innerHTML =
            '<option value="">Усі рахунки</option>' +
            state.overview.accounts
                .map((a) => `<option value="${a.name}">${a.name}</option>`)
                .join("");
    }

    const q = document.getElementById("tx-search").value.toLowerCase().trim();
    const typeF = document.getElementById("tx-filter-type").value;
    const accF = accSelect.value;

    const filtered = state.transactions.filter((tx) => {
        if (typeF && tx.type !== typeF) return false;
        if (accF && tx.account_name !== accF) return false;
        if (q) {
            const hay =
                `${tx.merchant || ""} ${tx.comment || ""} ${(tx.items || []).map((i) => i.item_name).join(" ")}`.toLowerCase();
            if (!hay.includes(q)) return false;
        }
        return true;
    });

    document.getElementById("all-tx-list").innerHTML = filtered.length
        ? filtered.map(txRowHtml).join("")
        : '<p style="color:var(--muted);font-size:14px;">Операцій за обраними фільтрами не знайдено.</p>';
}

async function exportExcel() {
    const lastDay = new Date(state.year, state.month, 0).getDate();
    const dateFrom = `${state.year}-${String(state.month).padStart(2, "0")}-01`;
    const dateTo = `${state.year}-${String(state.month).padStart(2, "0")}-${String(lastDay).padStart(2, "0")}`;
    const res = await fetch(
        `/api/analytics/export.xlsx?date_from=${dateFrom}&date_to=${dateTo}`,
        {
            headers: { Authorization: `Bearer ${state.token}` },
        },
    );
    if (!res.ok) return alert("Не вдалося завантажити Excel-файл");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `family_budget_${state.year}_${String(state.month).padStart(2, "0")}.xlsx`;
    a.click();
    URL.revokeObjectURL(url);
}

let analyticsMode = "month"; // "month" | "year"

async function setAnalyticsMode(mode) {
    analyticsMode = mode;
    const btnMonth = document.getElementById("pnl-mode-month");
    const btnYear = document.getElementById("pnl-mode-year");
    if (btnMonth && btnYear) {
        btnMonth.className =
            mode === "month"
                ? "btn btn-primary btn-sm"
                : "btn btn-ghost btn-sm";
        btnYear.className =
            mode === "year" ? "btn btn-primary btn-sm" : "btn btn-ghost btn-sm";
    }
    await loadTopExpensesPareto();
    if (state.pnl) renderAnalyticsUI(state.pnl);
}

async function loadTopExpensesPareto() {
    const excludeProj =
        document.getElementById("pnl-exclude-projects")?.checked || false;
    const monthParam = analyticsMode === "month" ? `&month=${state.month}` : "";
    try {
        const pareto = await api(
            `/api/analytics/top-expenses?year=${state.year}${monthParam}&exclude_projects=${excludeProj}`,
        );
        state.pareto = pareto;
        renderParetoBlock(pareto);
    } catch (err) {
        console.error("Помилка завантаження рейтингу Парето:", err);
    }
}

let matrixTxType = "expense";
let collapsedMatrixParents = new Set();

function setMatrixType(type) {
    matrixTxType = type;
    const btnExp = document.getElementById("matrix-type-expense");
    const btnInc = document.getElementById("matrix-type-income");
    if (btnExp && btnInc) {
        btnExp.className =
            type === "expense"
                ? "btn btn-primary btn-sm"
                : "btn btn-ghost btn-sm";
        btnInc.className =
            type === "income"
                ? "btn btn-primary btn-sm"
                : "btn btn-ghost btn-sm";
    }
    loadCategoryMatrix();
}

async function loadAnalyticsTab() {
    const excludeProj =
        document.getElementById("pnl-exclude-projects")?.checked || false;
    const monthParam = analyticsMode === "month" ? `&month=${state.month}` : "";
    try {
        const [pnl, matrix, pareto] = await Promise.all([
            api(
                `/api/analytics/pnl?year=${state.year}&month=${state.month}&exclude_projects=${excludeProj}`,
            ),
            api(
                `/api/analytics/category-matrix?year=${state.year}&tx_type=${matrixTxType}&exclude_projects=${excludeProj}`,
            ),
            api(
                `/api/analytics/top-expenses?year=${state.year}${monthParam}&exclude_projects=${excludeProj}`,
            ),
        ]);
        state.pnl = pnl;
        state.categoryMatrix = matrix;
        state.pareto = pareto;
        renderAnalyticsUI(pnl);
        renderCategoryMatrix(matrix);
        renderParetoBlock(pareto);
    } catch (err) {
        console.error("Помилка завантаження аналітики:", err);
    }
}

async function loadCategoryMatrix() {
    const excludeProj =
        document.getElementById("pnl-exclude-projects")?.checked || false;
    try {
        const matrix = await api(
            `/api/analytics/category-matrix?year=${state.year}&tx_type=${matrixTxType}&exclude_projects=${excludeProj}`,
        );
        state.categoryMatrix = matrix;
        renderCategoryMatrix(matrix);
    } catch (err) {
        console.error("Помилка завантаження матриці категорій:", err);
    }
}

function formatTrendBadge(pct, invertColors = false) {
    if (pct === null || pct === undefined) {
        return `<span style="font-size:12px; color:var(--muted);">немає даних за мин. період</span>`;
    }
    const isPositive = pct > 0;
    const isNeutral = pct === 0;
    let badgeClass = "badge-blue";
    if (!isNeutral) {
        const good = invertColors ? !isPositive : isPositive;
        badgeClass = good ? "badge-green" : "badge-red";
    }
    const sign = isPositive ? "+" : "";
    const periodLabel =
        analyticsMode === "month" ? "до мин. міс." : "до мин. року";
    return `<span class="badge ${badgeClass}">${sign}${pct}%</span> <span style="font-size:12px; color:var(--muted);">${periodLabel}</span>`;
}

function renderAnalyticsUI(pnl) {
    const isMonth = analyticsMode === "month";
    const data = isMonth ? pnl.monthly : pnl.yearly;
    const periodTitle = isMonth
        ? `${UK_MONTHS[pnl.month - 1]} ${pnl.year}`
        : `${pnl.year} рік`;

    const incTrend = isMonth ? data.income_mom_pct : data.income_yoy_pct;
    const expTrend = isMonth ? data.expense_mom_pct : data.expense_yoy_pct;

    // 4-та картка: для місяця показуємо виконання бюджету (якщо заданий), для року — середньомісячні витрати
    let fourthCardHtml = "";
    if (isMonth && data.budget_planned > 0) {
        const isOver = data.budget_diff < 0;
        fourthCardHtml = `
            <div class="card">
                <div class="kpi-label">План / Факт бюджету</div>
                <div class="kpi-value" style="color:${isOver ? "var(--red)" : "var(--green)"}">
                    ${isOver ? "-" : "+"}${fmt(Math.abs(data.budget_diff))}
                </div>
                <div style="margin-top:6px; font-size:12px; color:var(--muted);">
                    ${isOver ? "Перевищення плану" : "Економія від плану"} (${fmt(data.budget_planned)})
                </div>
            </div>
        `;
    } else {
        const activeMonths =
            pnl.months.filter((m) => m.expense > 0).length || 1;
        const avgExp = pnl.yearly.expense / activeMonths;
        fourthCardHtml = `
            <div class="card">
                <div class="kpi-label">Середні витрати / міс.</div>
                <div class="kpi-value">${fmt(avgExp)}</div>
                <div style="margin-top:6px; font-size:12px; color:var(--muted);">
                    За ${activeMonths} активних міс. ${pnl.year} р.
                </div>
            </div>
        `;
    }

    const srColor =
        data.savings_rate >= 20
            ? "var(--green)"
            : data.savings_rate > 0
              ? "var(--accent)"
              : "var(--red)";

    document.getElementById("pnl-kpi-grid").innerHTML = `
        <div class="card">
            <div class="kpi-label">Доходи (${periodTitle})</div>
            <div class="kpi-value" style="color:var(--green)">+${fmt(data.income)}</div>
            <div style="margin-top:6px;">${formatTrendBadge(incTrend, false)}</div>
        </div>
        <div class="card">
            <div class="kpi-label">Витрати (${periodTitle})</div>
            <div class="kpi-value" style="color:var(--red)">-${fmt(data.expense)}</div>
            <div style="margin-top:6px;">${formatTrendBadge(expTrend, true)}</div>
        </div>
        <div class="card">
            <div class="kpi-label">Чистий результат / Норма заощаджень</div>
            <div class="kpi-value" style="color:${data.net_savings >= 0 ? "var(--text)" : "var(--red)"}">
                ${data.net_savings > 0 ? "+" : ""}${fmt(data.net_savings)}
            </div>
            <div style="margin-top:6px; font-size:13px;">
                Savings Rate: <b style="color:${srColor};">${data.savings_rate}%</b>
            </div>
        </div>
        ${fourthCardHtml}
    `;

    // Графік доходів, витрат та лінії заощаджень
    drawChart("yearlyChart", {
        data: {
            labels: pnl.months.map((m) => m.label),
            datasets: [
                {
                    type: "bar",
                    label: "Доходи",
                    data: pnl.months.map((m) => m.income),
                    backgroundColor: "#10B981",
                    borderRadius: 6,
                },
                {
                    type: "bar",
                    label: "Витрати",
                    data: pnl.months.map((m) => m.expense),
                    backgroundColor: "#0066FF",
                    borderRadius: 6,
                },
                {
                    type: "line",
                    label: "Чисті заощадження",
                    data: pnl.months.map((m) => m.net_savings),
                    borderColor: "#F59E0B",
                    backgroundColor: "#F59E0B",
                    tension: 0.3,
                    pointRadius: 3,
                },
            ],
        },
        options: { responsive: true, maintainAspectRatio: false },
    });

    // Графік чистого капіталу
    const snaps = state.overview.net_worth_history || [];
    drawChart("netWorthChart", {
        type: "line",
        data: {
            labels: snaps.map((s) => s.date),
            datasets: [
                {
                    label: "Чистий капітал (UAH)",
                    data: snaps.map((s) => s.total_net_worth_uah),
                    borderColor: "#10B981",
                    backgroundColor: "rgba(16, 185, 129, 0.1)",
                    fill: true,
                    tension: 0.3,
                },
            ],
        },
        options: { responsive: true, maintainAspectRatio: false },
    });

    // Помісячна таблиця P&L
    document.getElementById("pnl-table-title").textContent =
        `Помісячний звіт P&L за ${pnl.year} рік`;
    const tbody = document.getElementById("pnl-months-tbody");
    tbody.innerHTML =
        pnl.months
            .map((m) => {
                const isSelected = m.month === pnl.month;
                const rowBg = isSelected
                    ? "background: var(--accent-soft);"
                    : "";
                const netClass = m.net_savings >= 0 ? "amt-in" : "amt-out";
                const netSign = m.net_savings > 0 ? "+" : "";
                const momHtml =
                    m.expense_mom_pct === null
                        ? "—"
                        : `<span class="badge ${m.expense_mom_pct <= 0 ? "badge-green" : "badge-red"}">${m.expense_mom_pct > 0 ? "+" : ""}${m.expense_mom_pct}%</span>`;

                return `
                    <tr style="border-bottom: 1px solid var(--border); ${rowBg}">
                        <td style="padding: 11px 8px; font-weight: ${isSelected ? "700" : "500"};">
                            ${m.full_name} ${isSelected ? "•" : ""}
                        </td>
                        <td style="padding: 11px 8px; text-align: right; color: var(--green); font-weight: 600;">
                            +${fmt(m.income)}
                        </td>
                        <td style="padding: 11px 8px; text-align: right; font-weight: 600;">
                            -${fmt(m.expense)}
                        </td>
                        <td style="padding: 11px 8px; text-align: right;">
                            ${momHtml}
                        </td>
                        <td style="padding: 11px 8px; text-align: right; font-weight: 700;" class="${netClass}">
                            ${netSign}${fmt(m.net_savings)}
                        </td>
                        <td style="padding: 11px 8px; text-align: right; font-weight: 600;">
                            ${m.savings_rate}%
                        </td>
                    </tr>
                `;
            })
            .join("") +
        `
        <tr style="background: var(--bg); font-weight: 700;">
            <td style="padding: 12px 8px;">Разом за ${pnl.year} рік</td>
            <td style="padding: 12px 8px; text-align: right; color: var(--green);">+${fmt(pnl.yearly.income)}</td>
            <td style="padding: 12px 8px; text-align: right;">-${fmt(pnl.yearly.expense)}</td>
            <td style="padding: 12px 8px; text-align: right;">—</td>
            <td style="padding: 12px 8px; text-align: right;" class="${pnl.yearly.net_savings >= 0 ? "amt-in" : "amt-out"}">
                ${pnl.yearly.net_savings > 0 ? "+" : ""}${fmt(pnl.yearly.net_savings)}
            </td>
            <td style="padding: 12px 8px; text-align: right;">${pnl.yearly.savings_rate}%</td>
        </tr>
    `;
}

function renderPlanningTab() {
    renderBudgets();

    const goals = state.overview.goals || [];
    document.getElementById("goals-list").innerHTML = goals.length
        ? goals
              .map((g) => {
                  const pct =
                      g.target_amount > 0
                          ? Math.min(
                                100,
                                Math.round(
                                    (g.current_amount / g.target_amount) * 100,
                                ),
                            )
                          : 0;
                  return `
                      <div style="padding:12px 0; border-bottom:1px solid var(--border);">
                        <div style="display:flex; justify-content:space-between; font-weight:600; font-size:14px;">
                          <span>🎯 ${g.name}</span>
                          <span>${pct}%</span>
                        </div>
                        <div style="font-size:13px; color:var(--muted); margin-top:2px;">
                          Накопичено: ${fmt(g.current_amount, g.currency)} із ${fmt(g.target_amount, g.currency)}
                        </div>
                        <div class="progress-track"><div class="progress-fill" style="width:${pct}%; background:var(--green);"></div></div>
                      </div>
                    `;
              })
              .join("")
        : '<p style="color:var(--muted);font-size:14px;">Цілей ще немає. Додайте першу сімейну ціль!</p>';
}
function openModal(html) {
    document.getElementById("modal-content").innerHTML = html;
    document.getElementById("modal-root").classList.remove("hidden");
}

function closeModal() {
    document.getElementById("modal-root").classList.add("hidden");
}

let isSplitMode = false;

function getLocalDateTimeNow() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function buildGroupedCategoryOptions(selectedId = null) {
    const cats = state.overview?.categories || [];
    const expTree = buildCategoryTree(cats.filter((c) => c.type !== "income"));
    const incTree = buildCategoryTree(cats.filter((c) => c.type === "income"));

    const mapOpt = (c) => {
        const prefix = c.level > 0 ? `${"\u00A0\u00A0".repeat(c.level)}↳ ` : "";
        return `<option value="${c.id}" data-type="${c.type || "expense"}" ${c.id === selectedId ? "selected" : ""}>${prefix}${c.icon || ""} ${c.name}</option>`;
    };

    return `
        <optgroup label="🔴 Витрати">
            ${expTree.map(mapOpt).join("")}
        </optgroup>
        <optgroup label="🟢 Доходи">
            ${incTree.map(mapOpt).join("")}
        </optgroup>
    `;
}

function openTxModal(preselectedAccountId = null) {
    isSplitMode = false;
    const targetId = preselectedAccountId || state.activeAccountId;
    const accOpts = state.overview.accounts
        .map(
            (a) =>
                `<option value="${a.id}" ${a.id === targetId ? "selected" : ""}>${a.name} (${a.currency})</option>`,
        )
        .join("");

    openModal(`
        <div class="card-header">
            <div style="display:flex; align-items:center; gap:10px;">
                <h3 style="font-size:18px;font-weight:700;">Нова операція</h3>
                <span id="tx-auto-type-badge" class="badge badge-red">Витрата</span>
            </div>
            <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
        </div>
        <form onsubmit="submitTx(event)">
            <div style="display:flex; gap:8px; align-items:flex-end; margin-bottom:14px;">
                <div class="field" id="single-cat-wrap" style="flex:1; margin-bottom:0;">
                    <label>Категорія</label>
                    <select id="tx-cat" class="input" onchange="syncAutoTxType()">
                        ${buildGroupedCategoryOptions()}
                    </select>
                </div>
                <button type="button" id="toggle-split-btn" class="btn btn-ghost" style="height:42px;" onclick="toggleSplitReceipt()">
                    🧾 Груповий чек
                </button>
            </div>

            <div class="field">
                <label>Дата та час</label>
                <input type="datetime-local" id="tx-date" class="input" value="${getLocalDateTimeNow()}" required />
            </div>

            <div class="field"><label>Рахунок</label><select id="tx-acc" class="input" required>${accOpts}</select></div>
            <div class="field"><label>Проєкт (необов'язково)</label><select id="tx-project" class="input">${buildProjectOptionsHtml(null)}</select></div>

            <div id="single-tx-fields">
                <div class="field"><label>Сума</label><input type="number" step="0.01" min="0.01" id="tx-amount" class="input" required /></div>
            </div>

            <div id="split-tx-fields" class="hidden" style="background:var(--bg); padding:12px; border-radius:14px; margin-bottom:14px;">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
                    <span style="font-size:13px; font-weight:600;">Позиції чека</span>
                    <button type="button" class="btn btn-ghost btn-sm" onclick="addSplitRow()">+ Додати позицію</button>
                </div>
                <div id="split-rows-container" style="display:flex; flex-direction:column; gap:8px;"></div>
                <div style="display:flex; justify-content:space-between; align-items:center; margin-top:12px; padding-top:10px; border-top:1px solid var(--border); font-weight:700; font-size:15px;">
                    <span>Разом по чеку:</span>
                    <span id="split-total-label">0.00</span>
                </div>
            </div>

            <div class="field">
                <label>Магазин / Загальний коментар</label>
                <input type="text" id="tx-comment" class="input" placeholder="Наприклад: Сільпо, Зарплата..." />
            </div>

            <button type="submit" class="btn btn-primary btn-full">Зберегти операцію</button>
        </form>
    `);

    syncAutoTxType();
}

function getDetectedTxType() {
    if (isSplitMode) {
        const firstSplit = document.querySelector(".split-cat");
        const opt = firstSplit?.options[firstSplit.selectedIndex];
        return opt?.dataset.type || "expense";
    }
    const catSelect = document.getElementById("tx-cat");
    const opt = catSelect?.options[catSelect.selectedIndex];
    return opt?.dataset.type || "expense";
}

function syncAutoTxType() {
    const type = getDetectedTxType();
    const badge = document.getElementById("tx-auto-type-badge");
    if (!badge) return;
    if (type === "income") {
        badge.textContent = "Дохід";
        badge.className = "badge badge-green";
    } else {
        badge.textContent = "Витрата";
        badge.className = "badge badge-red";
    }
}

function onTxTypeChange(val) {
    const isTransfer = val === "transfer";
    document
        .getElementById("to-acc-wrap")
        .classList.toggle("hidden", !isTransfer);
    document
        .getElementById("single-cat-wrap")
        .classList.toggle("hidden", isTransfer);
    document
        .getElementById("toggle-split-btn")
        .classList.toggle("hidden", isTransfer);
    if (isTransfer && isSplitMode) toggleSplitReceipt();
}

function toggleSplitReceipt() {
    isSplitMode = !isSplitMode;
    const btn = document.getElementById("toggle-split-btn");
    const singleWrap = document.getElementById("single-tx-fields");
    const splitWrap = document.getElementById("split-tx-fields");
    const amtInput = document.getElementById("tx-amount");

    btn.classList.toggle("btn-primary", isSplitMode);
    btn.classList.toggle("btn-ghost", !isSplitMode);
    singleWrap.classList.toggle("hidden", isSplitMode);
    splitWrap.classList.toggle("hidden", !isSplitMode);
    amtInput.required = !isSplitMode;

    if (
        isSplitMode &&
        document.getElementById("split-rows-container").children.length === 0
    ) {
        addSplitRow();
        addSplitRow();
    }
}

function addSplitRow() {
    const row = document.createElement("div");
    row.className = "split-row";
    row.style.cssText =
        "display:grid; grid-template-columns: 1fr 110px 32px; gap:8px; align-items:center;";
    row.innerHTML = `
        <select class="input split-cat" style="padding:8px 10px; font-size:13px;" onchange="syncAutoTxType()">
            ${buildGroupedCategoryOptions()}
        </select>
        <input type="number" step="0.01" min="0.01" class="input split-price" placeholder="Сума" required style="padding:8px 10px; font-size:13px;" oninput="recalcSplitTotal()" />
        <button type="button" class="btn btn-danger btn-sm" style="padding:6px;" onclick="this.parentElement.remove(); recalcSplitTotal(); syncAutoTxType();">✕</button>
    `;
    document.getElementById("split-rows-container").appendChild(row);
    syncAutoTxType();
}

function recalcSplitTotal() {
    const prices = [...document.querySelectorAll(".split-price")].map((el) =>
        Number(el.value || 0),
    );
    const sum = prices.reduce((a, b) => a + b, 0);
    document.getElementById("split-total-label").textContent = sum.toFixed(2);
}

async function submitTx(e) {
    e.preventDefault();
    const detectedType = getDetectedTxType();
    const dtVal = document.getElementById("tx-date").value;
    const projVal = document.getElementById("tx-project")?.value;
    const payload = {
        tx_type: detectedType,
        account_id: Number(document.getElementById("tx-acc").value),
        to_account_id: null,
        amount_from: Number(document.getElementById("tx-amount").value || 0),
        project_id: projVal ? Number(projVal) : null,
        category_id: Number(document.getElementById("tx-cat").value),
        comment: document.getElementById("tx-comment").value.trim() || null,
        created_at: dtVal
            ? dtVal.length === 16
                ? `${dtVal}:00`
                : dtVal
            : null,

        items: null,
    };

    if (isSplitMode) {
        const rows = [...document.querySelectorAll(".split-row")];
        if (!rows.length) return alert("Додайте хоча б одну позицію в чек.");
        payload.items = rows.map((r) => ({
            category_id: Number(r.querySelector(".split-cat").value),
            price: Number(r.querySelector(".split-price").value),
        }));
        payload.amount_from = payload.items.reduce((s, i) => s + i.price, 0);
        payload.category_id = payload.items[0].category_id;
    }

    try {
        await api("/api/dashboard/transactions", {
            method: "POST",
            body: JSON.stringify(payload),
        });
        closeModal();
        await reloadAllData();
        if (state.activeAccountId)
            await openAccountDetails(state.activeAccountId);
    } catch (err) {
        alert(err.message);
    }
}

function openAccountModal() {
    openModal(`
        <div class="card-header"><h3 style="font-size:18px;font-weight:700;">Новий рахунок або актив</h3><button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button></div>
        <form onsubmit="submitAccount(event)">
          <div class="field"><label>Назва</label><input type="text" id="acc-name" class="input" placeholder="Monobank, Квартира, Авто..." required /></div>
          <div class="field"><label>Розділ / Тип</label>
            <select id="acc-type" class="input">
              <option value="cash">Готівкові кошти</option>
              <option value="card">Безготівкові (Картка)</option>
              <option value="deposit">Безготівкові (Депозит / Скарбничка)</option>
              <option value="asset">Необоротний актив (Нерухомість, Авто)</option>
            </select>
          </div>
          <div class="field"><label>Валюта</label>
            <select id="acc-cur" class="input"><option value="UAH">UAH</option><option value="USD">USD</option><option value="EUR">EUR</option></select>
          </div>
          <div class="field"><label>Початковий баланс / Вартість</label><input type="number" step="0.01" id="acc-bal" class="input" value="0" required /></div>
          <div class="field"><label style="display:flex;align-items:center;gap:8px;cursor:pointer;"><input type="checkbox" id="acc-priv" /> Приватний рахунок (бачу лише я)</label></div>
          <button type="submit" class="btn btn-primary btn-full">Зберегти</button>
        </form>
      `);
}

async function submitAccount(e) {
    e.preventDefault();
    try {
        await api("/api/dashboard/accounts", {
            method: "POST",
            body: JSON.stringify({
                name: document.getElementById("acc-name").value,
                type: document.getElementById("acc-type").value,
                currency: document.getElementById("acc-cur").value,
                balance: Number(document.getElementById("acc-bal").value),
                is_private: document.getElementById("acc-priv").checked,
            }),
        });
        closeModal();
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

function openDebtModal() {
    const moneyAccs = (state.overview.accounts || [])
        .filter((a) => ["cash", "card", "deposit"].includes(a.type))
        .map(
            (a) => `<option value="${a.id}">${a.name} (${a.currency})</option>`,
        )
        .join("");

    openModal(`
        <div class="card-header"><h3 style="font-size:18px;font-weight:700;">Новий борг</h3><button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button></div>
        <form onsubmit="submitDebt(event)">
          <div class="field"><label>Контрагент (кому / хто винен)</label><input type="text" id="debt-name" class="input" placeholder="Олег, ПриватБанк..." required /></div>
          <div class="field"><label>Напрямок</label>
            <select id="debt-dir" class="input">
              <option value="receivable">Нам винні (ми позичили)</option>
              <option value="payable">Ми винні (нам позичили)</option>
            </select>
          </div>
          <div class="field"><label>Сума</label><input type="number" step="0.01" min="0.01" id="debt-amt" class="input" required /></div>
          <div class="field"><label>Валюта</label>
            <select id="debt-cur" class="input"><option value="UAH">UAH</option><option value="USD">USD</option><option value="EUR">EUR</option></select>
          </div>
          <div class="field"><label>Дата повернення (необов'язково)</label><input type="date" id="debt-due" class="input" /></div>
          <div class="field"><label>Списати / зарахувати на рахунок (необов'язково)</label>
            <select id="debt-acc" class="input"><option value="">Без руху по рахунках (зафіксувати факт)</option>${moneyAccs}</select>
          </div>
          <button type="submit" class="btn btn-primary btn-full">Зберегти борг</button>
        </form>
      `);
}

async function submitDebt(e) {
    e.preventDefault();
    const linked = document.getElementById("debt-acc").value;
    const due = document.getElementById("debt-due").value;
    try {
        await api("/api/dashboard/debts", {
            method: "POST",
            body: JSON.stringify({
                counterparty_name: document
                    .getElementById("debt-name")
                    .value.trim(),
                direction: document.getElementById("debt-dir").value,
                amount: Number(document.getElementById("debt-amt").value),
                currency: document.getElementById("debt-cur").value,
                due_date: due || null,
                linked_account_id: linked ? Number(linked) : null,
            }),
        });
        closeModal();
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

function openRepayDebtModal(debtId) {
    const debt = (state.overview.accounts || []).find((x) => x.id === debtId);
    if (!debt) return;

    const moneyAccs = (state.overview.accounts || []).filter((a) =>
        ["cash", "card", "savings"].includes(a.type),
    );
    if (!moneyAccs.length) {
        return alert(
            "Спочатку створіть грошовий рахунок (картку або готівку).",
        );
    }

    const isReceivable = debt.balance > 0;
    const maxAmt = Math.abs(Number(debt.balance));
    const accOpts = moneyAccs
        .map(
            (a) =>
                `<option value="${a.id}" data-cur="${a.currency}">${a.name} (${fmt(a.balance, a.currency)})</option>`,
        )
        .join("");

    openModal(`
        <div class="card-header">
            <h3 style="font-size:18px;font-weight:700;">💸 ${isReceivable ? "Повернення нам" : "Погашення нашого боргу"}</h3>
            <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
        </div>
        <form onsubmit="submitRepayDebt(event, ${debt.id})">
            <div style="background:var(--bg); padding:12px; border-radius:12px; margin-bottom:14px; font-size:13px;">
                <div><b>${debt.name}</b></div>
                <div style="color:var(--muted); margin-top:4px;">
                    Залишок до закриття: <b style="color:var(--text);">${fmt(maxAmt, debt.currency)}</b>
                </div>
            </div>

            <div class="field">
                <label>${isReceivable ? "На який рахунок зарахувати кошти" : "З якого рахунку списати кошти"}</label>
                <select id="repay-acc" class="input" onchange="updateRepayCurrencyUI(${debt.id})" required>
                    ${accOpts}
                </select>
            </div>

            <div class="field">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
                    <label style="margin:0;">Сума погашення (${debt.currency})</label>
                    <button type="button" class="btn btn-ghost btn-sm" style="padding:2px 8px; font-size:12px;" onclick="setFullRepayAmount(${maxAmt})">
                        Весь залишок (${maxAmt})
                    </button>
                </div>
                <input type="number" step="0.01" min="0.01" max="${maxAmt}" id="repay-amount" class="input" value="${maxAmt}" required oninput="recalcRepayTarget(${debt.id})" />
            </div>

            <div id="repay-fx-wrap" class="hidden" style="background:var(--bg); padding:12px; border-radius:12px; margin-bottom:14px;">
                <div class="field" style="margin-bottom:8px;">
                    <label id="repay-rate-label">Курс обміну</label>
                    <input type="number" step="0.0001" min="0.0001" id="repay-rate" class="input" value="1" oninput="recalcRepayTarget(${debt.id})" />
                </div>
                <div style="font-size:13px; color:var(--muted);">
                    Сума по рахунку: <b id="repay-target-preview" style="color:var(--text);">0.00</b>
                </div>
            </div>

            <div class="field">
                <label>Дата та час</label>
                <input type="datetime-local" id="repay-date" class="input" value="${getLocalDateTimeNow()}" required />
            </div>

            <div class="field">
                <label>Коментар (необов'язково)</label>
                <input type="text" id="repay-comment" class="input" placeholder="Часткове повернення, закриття боргу..." />
            </div>

            <button type="submit" class="btn btn-primary btn-full">Підтвердити платіж</button>
        </form>
    `);

    updateRepayCurrencyUI(debt.id);
}

function setFullRepayAmount(val) {
    const input = document.getElementById("repay-amount");
    if (input) {
        input.value = val;
        input.dispatchEvent(new Event("input"));
    }
}

function updateRepayCurrencyUI(debtId) {
    const debt = (state.overview.accounts || []).find((x) => x.id === debtId);
    const accSelect = document.getElementById("repay-acc");
    const acc = (state.overview.accounts || []).find(
        (x) => x.id === Number(accSelect?.value),
    );
    if (!debt || !acc) return;

    const isDiff = debt.currency !== acc.currency;
    const fxWrap = document.getElementById("repay-fx-wrap");
    fxWrap.classList.toggle("hidden", !isDiff);

    if (isDiff) {
        document.getElementById("repay-rate-label").textContent =
            `Курс (скільки ${acc.currency} за 1 ${debt.currency})`;
    }
    recalcRepayTarget(debtId);
}

function recalcRepayTarget(debtId) {
    const debt = (state.overview.accounts || []).find((x) => x.id === debtId);
    const acc = (state.overview.accounts || []).find(
        (x) => x.id === Number(document.getElementById("repay-acc")?.value),
    );
    if (!debt || !acc) return;

    const amt = Number(document.getElementById("repay-amount")?.value || 0);
    const rate = Number(document.getElementById("repay-rate")?.value || 1);
    const targetAmt =
        debt.currency !== acc.currency
            ? Math.round(amt * rate * 100) / 100
            : amt;

    const preview = document.getElementById("repay-target-preview");
    if (preview) preview.textContent = fmt(targetAmt, acc.currency);
}

async function submitRepayDebt(e, debtId) {
    e.preventDefault();
    const debt = (state.overview.accounts || []).find((x) => x.id === debtId);
    const accId = Number(document.getElementById("repay-acc").value);
    const acc = (state.overview.accounts || []).find((x) => x.id === accId);

    const amount = Number(document.getElementById("repay-amount").value);
    const rate = Number(document.getElementById("repay-rate")?.value || 1);
    const accountAmount =
        debt && acc && debt.currency !== acc.currency
            ? Math.round(amount * rate * 100) / 100
            : amount;
    const dtVal = document.getElementById("repay-date").value;

    try {
        const res = await api(`/api/dashboard/debts/${debtId}/repay`, {
            method: "POST",
            body: JSON.stringify({
                account_id: accId,
                amount: amount,
                account_amount: accountAmount,
                comment:
                    document.getElementById("repay-comment").value.trim() ||
                    null,
                created_at: dtVal
                    ? dtVal.length === 16
                        ? `${dtVal}:00`
                        : dtVal
                    : null,
            }),
        });
        closeModal();
        if (res.message) alert(res.message);
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

function openEditAccountModal(accId) {
    const a = (state.overview.accounts || []).find((x) => x.id === accId);
    if (!a) return;
    const isDebt = a.type === "debt";
    const typeField = isDebt
        ? `<input type="hidden" id="edit-acc-type" value="debt" />`
        : `<div class="field"><label>Розділ / Тип</label>
            <select id="edit-acc-type" class="input">
              <option value="cash" ${a.type === "cash" ? "selected" : ""}>Готівкові кошти</option>
              <option value="card" ${a.type === "card" ? "selected" : ""}>Безготівкові (Картка)</option>
              <option value="deposit" ${a.type === "deposit" ? "selected" : ""}>Безготівкові (Депозит)</option>
              <option value="asset" ${a.type === "asset" ? "selected" : ""}>Необоротний актив</option>
            </select>
          </div>`;

    openModal(`
        <div class="card-header"><h3 style="font-size:18px;font-weight:700;">Редагування запису</h3><button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button></div>
        <form onsubmit="submitEditAccount(event, ${a.id})">
          <div class="field"><label>Назва</label><input type="text" id="edit-acc-name" class="input" value="${a.name.replace(/"/g, "&quot;")}" required /></div>
          ${typeField}
          <div class="field"><label>${isDebt ? "Залишок боргу (+ нам винні, - ми винні)" : "Поточний баланс / Вартість"} (${a.currency})</label>
            <input type="number" step="0.01" id="edit-acc-bal" class="input" value="${a.balance}" required />
          </div>
          <div class="field"><label style="display:flex;align-items:center;gap:8px;cursor:pointer;"><input type="checkbox" id="edit-acc-priv" ${a.is_private ? "checked" : ""} /> Приватний рахунок</label></div>
          <button type="submit" class="btn btn-primary btn-full">Зберегти зміни</button>
        </form>
      `);
}

async function submitEditAccount(e, accId) {
    e.preventDefault();
    try {
        await api(`/api/dashboard/accounts/${accId}`, {
            method: "PATCH",
            body: JSON.stringify({
                name: document.getElementById("edit-acc-name").value,
                type: document.getElementById("edit-acc-type").value,
                balance: Number(document.getElementById("edit-acc-bal").value),
                is_private: document.getElementById("edit-acc-priv").checked,
            }),
        });
        closeModal();
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

async function deleteAccountItem(accId, name) {
    if (!confirm(`Видалити або архівувати «${name}»?`)) return;
    try {
        const res = await api(`/api/dashboard/accounts/${accId}`, {
            method: "DELETE",
        });
        if (res.message) alert(res.message);
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

function editBudgetLimit(catId) {
    const { cats, data } = getBudgetData();
    const cat = cats.find((c) => c.id === catId);
    const d = data[catId];

    openModal(`
      <div class="card-header"><h3 style="font-size:18px;font-weight:700;">Ліміт: ${cat.name}</h3><button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button></div>
      <form onsubmit="submitBudgetLimit(event, ${catId})">
        <div class="field">
          <label>Місячний ліміт (UAH)</label>
          <input type="number" step="0.01" min="0" id="bud-val" class="input" value="${d.ownLimit}" required />
        </div>
        <p style="font-size:12px; color:var(--muted); margin-bottom:12px;">
          0 = без власного ліміту.${d.childLimit > 0 ? ` Інакше не менше ${fmt(d.childLimit)} (сума підкатегорій).` : ""}
        </p>
        <button type="submit" class="btn btn-primary btn-full">Зберегти ліміт</button>
      </form>`);
}

async function submitBudgetLimit(e, catId) {
    e.preventDefault();
    const value = Number(document.getElementById("bud-val").value);
    const { cats, data } = getBudgetData({ [catId]: value });
    for (
        let c = cats.find((x) => x.id === catId);
        c;
        c = cats.find((x) => x.id === c.parent_id)
    ) {
        const d = data[c.id];
        if (d.ownLimit > 0 && d.childLimit > d.ownLimit) {
            return alert(
                `«${c.name}»: ліміт ${fmt(d.ownLimit)} менший за суму підкатегорій ${fmt(d.childLimit)}. Збільште його або зменште ліміти підкатегорій.`,
            );
        }
    }
    try {
        await api("/api/dashboard/budgets", {
            method: "POST",
            body: JSON.stringify({
                category_id: catId,
                year: state.year,
                month: state.month,
                limit_amount: Number(document.getElementById("bud-val").value),
            }),
        });
        closeModal();
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}
function openGoalModal() {
    openModal(`
                <div class="card-header"><h3 style="font-size:18px;font-weight:700;">Нова фінансова ціль</h3><button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button></div>
                <form onsubmit="submitGoal(event)">
                  <div class="field"><label>Назва цілі</label><input type="text" id="goal-name" class="input" placeholder="Відпустка, резервний фонд..." required /></div>
                  <div class="field"><label>Цільова сума</label><input type="number" step="0.01" id="goal-target" class="input" required /></div>
                  <div class="field"><label>Валюта</label><select id="goal-cur" class="input"><option value="UAH">UAH</option><option value="USD">USD</option><option value="EUR">EUR</option></select></div>
                  <button type="submit" class="btn btn-primary btn-full">Створити ціль</button>
                </form>
              `);
}

async function submitGoal(e) {
    e.preventDefault();
    try {
        await api("/api/dashboard/goals", {
            method: "POST",
            body: JSON.stringify({
                name: document.getElementById("goal-name").value,
                target_amount: Number(
                    document.getElementById("goal-target").value,
                ),
                currency: document.getElementById("goal-cur").value,
            }),
        });
        closeModal();
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

function buildCategoryTree(cats, parentId = null, level = 0) {
    return cats
        .filter((c) => (c.parent_id ?? null) === parentId)
        .flatMap((c) => [
            { ...c, level },
            ...buildCategoryTree(cats, c.id, level + 1),
        ]);
}

function renderCategoriesTab() {
    const cats = state.overview?.categories || [];
    const expTree = buildCategoryTree(cats.filter((c) => c.type !== "income"));
    const incTree = buildCategoryTree(cats.filter((c) => c.type === "income"));

    document.getElementById("exp-cat-count").textContent = expTree.length;
    document.getElementById("inc-cat-count").textContent = incTree.length;

    const renderTreeHtml = (nodes) =>
        nodes.length
            ? nodes
                  .map(
                      (c) => `
                <div class="tx-row" style="padding-left: ${c.level * 24}px;">
                    <div class="tx-left">
                        <div class="tx-icon" style="${c.level > 0 ? "width:32px;height:32px;font-size:15px;" : ""}">
                            ${c.level > 0 ? "↳ " : ""}${c.icon || "📁"}
                        </div>
                        <div class="tx-title" style="${c.level > 0 ? "font-weight:500;" : ""}">
                            ${c.name}
                        </div>
                    </div>
                    <div style="display:flex; gap:6px;">
                        <button class="btn btn-ghost btn-sm" title="Додати підкатегорію" onclick="openCategoryModal('${c.type}', ${c.id})">+ Підкатегорія</button>
                        <button class="btn btn-ghost btn-sm" title="Редагувати" onclick="openEditCategoryModal(${c.id})">✏️</button>
                        <button class="btn btn-danger btn-sm" title="Видалити" onclick="deleteCategoryItem(${c.id}, '${c.name.replace(/'/g, "\\'")}')">🗑️</button>
                    </div>
                </div>
            `,
                  )
                  .join("")
            : '<p style="color:var(--muted); font-size:14px;">У цій групі ще немає категорій.</p>';

    document.getElementById("expense-categories-list").innerHTML =
        renderTreeHtml(expTree);
    document.getElementById("income-categories-list").innerHTML =
        renderTreeHtml(incTree);
}

function getParentOptionsHtml(type, excludeId = null, selectedParentId = null) {
    const sameTypeCats = (state.overview?.categories || []).filter(
        (c) => c.type === type && c.id !== excludeId,
    );
    const tree = buildCategoryTree(sameTypeCats);
    return (
        '<option value="">— Без батьківської (коренева) —</option>' +
        tree
            .map(
                (c) =>
                    `<option value="${c.id}" ${c.id === selectedParentId ? "selected" : ""}>${"— ".repeat(c.level)}${c.icon || ""} ${c.name}</option>`,
            )
            .join("")
    );
}

function updateCategoryParentSelect(
    typeSelectId,
    parentSelectId,
    excludeId = null,
) {
    const type = document.getElementById(typeSelectId).value;
    document.getElementById(parentSelectId).innerHTML = getParentOptionsHtml(
        type,
        excludeId,
        null,
    );
}

function openCategoryModal(defaultType = "expense", defaultParentId = null) {
    openModal(`
        <div class="card-header">
            <h3 style="font-size:18px;font-weight:700;">${defaultParentId ? "Нова підкатегорія" : "Нова категорія"}</h3>
            <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
        </div>
        <form onsubmit="submitCategory(event)">
            <div class="field">
                <label>Назва</label>
                <input type="text" id="cat-name" class="input" placeholder="Продукти, М'ясо, Зарплата..." required />
            </div>
            <div class="field">
                <label>Тип</label>
                <select id="cat-type" class="input" onchange="updateCategoryParentSelect('cat-type', 'cat-parent')">
                    <option value="expense" ${defaultType === "expense" ? "selected" : ""}>🔴 Витрата</option>
                    <option value="income" ${defaultType === "income" ? "selected" : ""}>🟢 Дохід</option>
                </select>
            </div>
            <div class="field">
                <label>Батьківська категорія (необов'язково)</label>
                <select id="cat-parent" class="input">
                    ${getParentOptionsHtml(defaultType, null, defaultParentId)}
                </select>
            </div>
            <div class="field">
                <label>Іконка (емодзі)</label>
                <input type="text" id="cat-icon" class="input" placeholder="🛒" maxlength="4" />
            </div>
            <button type="submit" class="btn btn-primary btn-full">Створити</button>
        </form>
    `);
}

async function submitCategory(e) {
    e.preventDefault();
    const parentVal = document.getElementById("cat-parent").value;
    try {
        await api("/api/dashboard/categories", {
            method: "POST",
            body: JSON.stringify({
                name: document.getElementById("cat-name").value.trim(),
                type: document.getElementById("cat-type").value,
                parent_id: parentVal ? Number(parentVal) : null,
                icon: document.getElementById("cat-icon").value.trim() || null,
            }),
        });
        closeModal();
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

function openEditCategoryModal(catId) {
    const c = (state.overview.categories || []).find((x) => x.id === catId);
    if (!c) return;

    openModal(`
        <div class="card-header">
            <h3 style="font-size:18px;font-weight:700;">Редагування категорії</h3>
            <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
        </div>
        <form onsubmit="submitEditCategory(event, ${c.id})">
            <div class="field">
                <label>Назва</label>
                <input type="text" id="edit-cat-name" class="input" value="${c.name.replace(/"/g, "&quot;")}" required />
            </div>
            <div class="field">
                <label>Тип</label>
                <select id="edit-cat-type" class="input" onchange="updateCategoryParentSelect('edit-cat-type', 'edit-cat-parent', ${c.id})">
                    <option value="expense" ${c.type === "expense" ? "selected" : ""}>🔴 Витрата</option>
                    <option value="income" ${c.type === "income" ? "selected" : ""}>🟢 Дохід</option>
                </select>
            </div>
            <div class="field">
                <label>Батьківська категорія</label>
                <select id="edit-cat-parent" class="input">
                    ${getParentOptionsHtml(c.type, c.id, c.parent_id)}
                </select>
            </div>
            <div class="field">
                <label>Іконка (емодзі)</label>
                <input type="text" id="edit-cat-icon" class="input" value="${c.icon || ""}" maxlength="4" />
            </div>
            <button type="submit" class="btn btn-primary btn-full">Зберегти зміни</button>
        </form>
    `);
}

async function submitEditCategory(e, catId) {
    e.preventDefault();
    const parentVal = document.getElementById("edit-cat-parent").value;
    try {
        await api(`/api/dashboard/categories/${catId}`, {
            method: "PATCH",
            body: JSON.stringify({
                name: document.getElementById("edit-cat-name").value.trim(),
                type: document.getElementById("edit-cat-type").value,
                parent_id: parentVal ? Number(parentVal) : null,
                icon:
                    document.getElementById("edit-cat-icon").value.trim() ||
                    null,
            }),
        });
        closeModal();
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

async function deleteCategoryItem(catId, name) {
    if (!confirm(`Видалити категорію «${name}»?`)) return;
    try {
        await api(`/api/dashboard/categories/${catId}`, {
            method: "DELETE",
        });
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

function openProfileModal() {
    openModal(`
                <div class="card-header"><h3 style="font-size:18px;font-weight:700;">Профіль учасника</h3><button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button></div>
                <div style="font-size:14px; margin-bottom:16px;">
                  <p><b>Ім'я:</b> ${state.user.name}</p>
                  <p style="margin-top:6px;"><b>Email:</b> ${state.user.email || "—"}</p>
                  <p style="margin-top:6px;"><b>Telegram ID:</b> ${state.user.telegram_id || "не прив’язано"}</p>
                </div>
                <button class="btn btn-danger btn-full" onclick="closeModal(); logout();">Вийти з акаунту</button>
              `);
}

initApp();

function buildProjectOptionsHtml(selectedId = null, includeArchived = false) {
    const projects = (state.overview?.projects || []).filter(
        (p) => includeArchived || p.is_active || p.id === selectedId,
    );
    return (
        '<option value="">— Без проєкту —</option>' +
        projects
            .map(
                (p) =>
                    `<option value="${p.id}" ${p.id === selectedId ? "selected" : ""}>📁 ${p.name}${!p.is_active ? " (архів)" : ""}</option>`,
            )
            .join("")
    );
}

function resetProjectsDates() {
    document.getElementById("proj-date-from").value = "";
    document.getElementById("proj-date-to").value = "";
    loadProjectsTab();
}

async function loadProjectsTab() {
    const grid = document.getElementById("projects-grid");
    if (!grid) return;

    const dFrom = document.getElementById("proj-date-from")?.value || "";
    const dTo = document.getElementById("proj-date-to")?.value || "";
    const params = new URLSearchParams();
    if (dFrom) params.set("date_from", dFrom);
    if (dTo) params.set("date_to", dTo);

    try {
        const pnlList = await api(
            `/api/analytics/projects?${params.toString()}`,
        );
        const metaMap = Object.fromEntries(
            (state.overview?.projects || []).map((p) => [p.id, p]),
        );

        if (!pnlList.length) {
            grid.innerHTML =
                '<div class="card"><p style="color:var(--muted);">Проєктів ще немає. Створіть перший проєкт для обліку ремонту, відпустки чи оренди нерухомості.</p></div>';
            return;
        }

        grid.innerHTML = pnlList
            .map((p) => {
                const meta = metaMap[p.project_id] || {};
                const netClass = p.net_profit_uah >= 0 ? "amt-in" : "amt-out";
                const netSign = p.net_profit_uah > 0 ? "+" : "";

                return `
                <div class="card" style="${!p.is_active ? "opacity:0.7;" : ""}">
                    <div class="card-header">
                        <div>
                            <div style="display:flex; align-items:center; gap:8px;">
                                <span style="font-size:17px; font-weight:700;">📁 ${p.name}</span>
                                ${!p.is_active ? '<span class="badge">Архів</span>' : ""}
                            </div>
                            ${meta.linked_asset_name ? `<div style="font-size:12px; color:var(--muted); margin-top:4px;">🏠 Актив: ${meta.linked_asset_name}</div>` : ""}
                        </div>
                        <div style="display:flex; gap:6px;">
                            <button class="btn btn-ghost btn-sm" title="Редагувати" onclick="openEditProjectModal(${p.project_id})">✏️</button>
                            <button class="btn btn-danger btn-sm" title="Видалити / Архівувати" onclick="deleteProjectItem(${p.project_id}, '${p.name.replace(/'/g, "\\'")}')">🗑️</button>
                        </div>
                    </div>

                    <div style="display:grid; grid-template-columns: repeat(3, 1fr); gap:10px; margin-top:12px; padding-top:12px; border-top:1px solid var(--border);">
                        <div>
                            <div style="font-size:12px; color:var(--muted);">Доходи</div>
                            <div class="amt-in" style="font-weight:700; font-size:15px;">+${fmt(p.income_uah, "UAH")}</div>
                        </div>
                        <div>
                            <div style="font-size:12px; color:var(--muted);">Витрати</div>
                            <div class="amt-out" style="font-weight:700; font-size:15px;">-${fmt(p.expense_uah, "UAH")}</div>
                        </div>
                        <div>
                            <div style="font-size:12px; color:var(--muted);">Чисте сальдо</div>
                            <div class="${netClass}" style="font-weight:700; font-size:15px;">${netSign}${fmt(p.net_profit_uah, "UAH")}</div>
                        </div>
                    </div>

                    ${
                        p.roi_percent !== null
                            ? `<div style="margin-top:12px; padding:8px 12px; border-radius:10px; background:var(--bg); display:flex; justify-content:space-between; align-items:center; font-size:13px;">
                                   <span style="color:var(--muted);">Річна дохідність (ROI):</span>
                                   <b class="${p.roi_percent >= 0 ? "amt-in" : "amt-out"}">${p.roi_percent}% річних</b>
                               </div>`
                            : ""
                    }
                </div>
            `;
            })
            .join("");
    } catch (err) {
        grid.innerHTML = `<div class="card" style="color:var(--danger);">${err.message}</div>`;
    }
}

function getAssetOptionsHtml(selectedId = null) {
    const assets = (state.overview?.accounts || []).filter(
        (a) => a.type === "asset",
    );
    return (
        '<option value="">— Без прив\'язки до активу —</option>' +
        assets
            .map(
                (a) =>
                    `<option value="${a.id}" ${a.id === selectedId ? "selected" : ""}>🏠 ${a.name} (${fmt(a.balance, a.currency)})</option>`,
            )
            .join("")
    );
}

function openProjectModal() {
    openModal(`
        <div class="card-header">
            <h3 style="font-size:18px;font-weight:700;">Новий проєкт</h3>
            <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
        </div>
        <form onsubmit="submitProject(event)">
            <div class="field">
                <label>Назва проєкту</label>
                <input type="text" id="proj-name" class="input" placeholder="Ремонт квартири, Відпустка, Оренда..." required />
            </div>
            <div class="field">
                <label>Прив'язка до об'єкта нерухомості / активу (для розрахунку ROI)</label>
                <select id="proj-asset" class="input">
                    ${getAssetOptionsHtml(null)}
                </select>
            </div>
            <button type="submit" class="btn btn-primary btn-full">Створити проєкт</button>
        </form>
    `);
}

async function submitProject(e) {
    e.preventDefault();
    const assetVal = document.getElementById("proj-asset").value;
    try {
        await api("/api/dashboard/projects", {
            method: "POST",
            body: JSON.stringify({
                name: document.getElementById("proj-name").value.trim(),
                linked_asset_id: assetVal ? Number(assetVal) : null,
                is_active: true,
            }),
        });
        closeModal();
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

function openEditProjectModal(projectId) {
    const p = (state.overview?.projects || []).find((x) => x.id === projectId);
    if (!p) return;

    openModal(`
        <div class="card-header">
            <h3 style="font-size:18px;font-weight:700;">Редагування проєкту</h3>
            <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
        </div>
        <form onsubmit="submitEditProject(event, ${p.id})">
            <div class="field">
                <label>Назва проєкту</label>
                <input type="text" id="edit-proj-name" class="input" value="${p.name.replace(/"/g, "&quot;")}" required />
            </div>
            <div class="field">
                <label>Прив'язка до активу (для ROI)</label>
                <select id="edit-proj-asset" class="input">
                    ${getAssetOptionsHtml(p.linked_asset_id)}
                </select>
            </div>
            <div class="field" style="display:flex; align-items:center; gap:8px;">
                <input type="checkbox" id="edit-proj-active" ${p.is_active ? "checked" : ""} />
                <label for="edit-proj-active" style="margin:0;">Активний проєкт (показувати у списках вибору)</label>
            </div>
            <button type="submit" class="btn btn-primary btn-full">Зберегти зміни</button>
        </form>
    `);
}

async function submitEditProject(e, projectId) {
    e.preventDefault();
    const assetVal = document.getElementById("edit-proj-asset").value;
    try {
        await api(`/api/dashboard/projects/${projectId}`, {
            method: "PATCH",
            body: JSON.stringify({
                name: document.getElementById("edit-proj-name").value.trim(),
                linked_asset_id: assetVal ? Number(assetVal) : null,
                is_active: document.getElementById("edit-proj-active").checked,
            }),
        });
        closeModal();
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

async function deleteProjectItem(projectId, name) {
    if (
        !confirm(
            `Видалити проєкт «${name}»? Якщо до нього прив'язані операції, він буде переведений в архів.`,
        )
    )
        return;
    try {
        const res = await api(`/api/dashboard/projects/${projectId}`, {
            method: "DELETE",
        });
        if (res.message) alert(res.message);
        await reloadAllData();
    } catch (err) {
        alert(err.message);
    }
}

let qifImportState = {
    file: null,
    preview: null,
};

const QIF_AUTO_HINTS = {
    питание: "продукт",
    "общественный транспорт": "транспорт",
    "медикаменты и лечение": "здоров",
    лекарств: "здоров",
    одежда: "одяг",
    "хозяйственные расходы": "господар",
    "коммунальные услуги": "комунал",
    "мобильная связь": "мобільний зв'язок",
    развлечение: "розваг",
    подарок: "подарун",
    "учеба детей": "навчан",
    школа: "школ",
    канцтовари: "канц",
    "бытовая техника": "технік",
    мебель: "меблі",
    "материалы для ремонта": "ремонт",
    инструменты: "інструмент",
    зарплата: "зарплат",
    аванс: "аванс",
    бонус: "бонус",
    шабашка: "шабашка",
    "сдача квартиры": "оренд",
    репетиторство: "репетитор",
    алименты: "алімент",
    мурик: "мурік",
    "хозяйственные расходы": "господар",
    "материалы для ремонта": "ремонт",
    "учеба детей": "навчання",
    подарок: "подарунки",
    "материалы для ремонта": "ремонт",
    школа: "витрати на школу",
    маникюр: "догляд",
    "предметы туалета": "господа",
    доця: "діанка",
    картриджи: "картриджи до принтера",
    "семейные расходы": "господар",
    инструменты: "інструменти",
    "оля: Торговля": "торгівля",
    "возврат долгов": "повернення",
    виталик: "віталік",
};

function guessCategoryId(rawName, txType) {
    const cats = (state.overview?.categories || []).filter(
        (c) => c.type === txType,
    );
    if (!cats.length) return "";

    const norm = rawName.toLowerCase();
    const lastPart = norm.split(":").pop().trim();

    const direct = cats.find(
        (c) =>
            c.name.toLowerCase() === lastPart ||
            lastPart.includes(c.name.toLowerCase()) ||
            c.name.toLowerCase().includes(lastPart),
    );
    if (direct) return direct.id;

    for (const [ruKey, ukSub] of Object.entries(QIF_AUTO_HINTS)) {
        if (norm.includes(ruKey)) {
            const matched = cats.find((c) =>
                c.name.toLowerCase().includes(ukSub),
            );
            if (matched) return matched.id;
        }
    }

    return "";
}

function guessAccountId(rawAccName) {
    const accs = state.overview?.accounts || [];
    const norm = rawAccName.toLowerCase().trim();
    const found = accs.find(
        (a) =>
            a.name.toLowerCase() === norm ||
            a.name.toLowerCase().includes(norm) ||
            norm.includes(a.name.toLowerCase()),
    );
    return found ? found.id : "";
}

function openQifImportModal() {
    qifImportState = { file: null, preview: null };
    const accOpts = (state.overview?.accounts || [])
        .map(
            (a) => `<option value="${a.id}">${a.name} (${a.currency})</option>`,
        )
        .join("");

    openModal(`
        <div class="card-header">
            <h3 style="font-size:18px;font-weight:700;">📥 Імпорт із Sanuel Family (.qif)</h3>
            <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
        </div>

        <div id="qif-step-1">
            <form onsubmit="analyzeQifFile(event)">
                <div class="field">
                    <label>1. Оберіть QIF-файл рахунку</label>
                    <input type="file" id="qif-file-input" class="input" accept=".qif,.txt" required />
                </div>

                <div class="field">
                    <label>2. Рахунок у нашій системі, в який завантажуємо дані</label>
                    <select id="qif-target-acc" class="input" required>${accOpts}</select>
                </div>

                <div class="field">
                    <label>3. Прив'язати всі доходи та витрати файлу до Проєкту (необов'язково)</label>
                    <select id="qif-project-id" class="input">${buildProjectOptionsHtml(null)}</select>
                </div>

                <div class="field" style="display:flex; flex-direction:column; gap:8px; background:var(--bg); padding:12px; border-radius:12px; font-size:13px;">
                    <label style="display:flex; align-items:center; gap:8px; margin:0; cursor:pointer;">
                        <input type="checkbox" id="qif-update-balance" />
                        <span>Перерахувати поточний баланс рахунку (зняти галочку, якщо залишок уже актуальний)</span>
                    </label>
                    <label style="display:flex; align-items:center; gap:8px; margin:0; cursor:pointer;">
                        <input type="checkbox" id="qif-dedup-transfers" checked />
                        <span>Автоматично пропускати дублікати переказів між рахунками</span>
                    </label>
                    <label style="display:flex; align-items:center; gap:8px; margin:0; cursor:pointer;">
                        <input type="checkbox" id="qif-import-adj" />
                        <span>Імпортувати службові коригування залишку (&lt;Служебный&gt;)</span>
                    </label>
                </div>

                <button type="submit" id="qif-analyze-btn" class="btn btn-primary btn-full">
                    Аналізувати файл →
                </button>
            </form>
        </div>

        <div id="qif-step-2" class="hidden"></div>
    `);
}
async function analyzeQifFile(e) {
    e.preventDefault();
    const fileInput = document.getElementById("qif-file-input");
    const file = fileInput?.files?.[0];
    if (!file) return alert("Оберіть файл .qif");

    const btn = document.getElementById("qif-analyze-btn");
    btn.disabled = true;
    btn.textContent = "Аналізуємо файл...";

    const formData = new FormData();
    formData.append("file", file);

    const headers = {
        "X-Telegram-Init-Data": window.Telegram?.WebApp?.initData || "",
    };
    if (state.token) headers["Authorization"] = `Bearer ${state.token}`;

    try {
        const res = await fetch("/api/dashboard/import/qif/preview", {
            method: "POST",
            headers: headers,
            body: formData,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Помилка аналізу файлу");

        qifImportState.file = file;
        qifImportState.preview = data;
        renderQifMappingStep(data);
    } catch (err) {
        alert(err.message);
        btn.disabled = false;
        btn.textContent = "Аналізувати файл →";
    }
}

function renderQifMappingStep(preview) {
    document.getElementById("qif-step-1").classList.add("hidden");
    const step2 = document.getElementById("qif-step-2");
    step2.classList.remove("hidden");

    const catRows = preview.categories
        .map((c, idx) => {
            const guessedId = guessCategoryId(c.raw_name, c.type);
            const mapKey = `${c.type}::${c.raw_name}`;
            const badge =
                c.type === "income"
                    ? '<span class="badge badge-green">Дохід</span>'
                    : '<span class="badge badge-red">Витрата</span>';

            return `
            <div style="display:grid; grid-template-columns: 1fr 1fr; gap:10px; align-items:center; padding:8px 0; border-bottom:1px solid var(--border);">
                <div>
                    <div style="font-size:13px; font-weight:600;">${c.raw_name}</div>
                    <div style="font-size:11px; color:var(--muted); margin-top:2px;">
                        ${badge} · ${c.count} оп. · ${fmt(c.total_amount, "UAH")}
                    </div>
                </div>
                <select class="input qif-cat-map" data-key="${mapKey.replace(/"/g, "&quot;")}" id="qif-cat-${idx}" style="padding:7px 10px; font-size:13px;">
                    <option value="">— Пропустити ці операції —</option>
                    ${buildGroupedCategoryOptions(guessedId || null)}
                </select>
            </div>
        `;
        })
        .join("");

    const transferRows = preview.transfer_accounts.length
        ? `
        <div style="margin-top:16px;">
            <div style="font-size:14px; font-weight:700; margin-bottom:8px;">⇄ Зіставлення рахунків для переказів</div>
            ${preview.transfer_accounts
                .map((t) => {
                    const guessedAccId = guessAccountId(t.raw_name);
                    return `
                    <div style="display:grid; grid-template-columns: 1fr 1fr; gap:10px; align-items:center; padding:8px 0; border-bottom:1px solid var(--border);">
                        <div>
                            <div style="font-size:13px; font-weight:600;">«${t.raw_name}»</div>
                            <div style="font-size:11px; color:var(--muted);">${t.count} переказів</div>
                        </div>
                        <select class="input qif-acc-map" data-key="${t.raw_name.replace(/"/g, "&quot;")}" style="padding:7px 10px; font-size:13px;">
                            <option value="">— Пропустити перекази —</option>
                            ${(state.overview?.accounts || [])
                                .map(
                                    (a) =>
                                        `<option value="${a.id}" ${a.id === guessedAccId ? "selected" : ""}>${a.name} (${a.currency})</option>`,
                                )
                                .join("")}
                        </select>
                    </div>
                `;
                })
                .join("")}
        </div>
    `
        : "";

    step2.innerHTML = `
        <div style="background:var(--bg); padding:12px; border-radius:12px; margin-bottom:14px; font-size:13px;">
            <div>Знайдено записів: <b>${preview.total_records}</b> (період: <b>${preview.date_from}</b> — <b>${preview.date_to}</b>)</div>
            <div style="color:var(--muted); margin-top:4px;">Перевірте зіставлення категорій (частину підібрано автоматично).</div>
        </div>

        <div style="max-height: 360px; overflow-y: auto; padding-right: 4px; margin-bottom: 14px;">
            <div style="font-size:14px; font-weight:700; margin-bottom:6px;">🏷️ Категорії (${preview.categories.length})</div>
            ${catRows}
            ${transferRows}
        </div>

        <div style="display:flex; gap:8px;">
            <button type="button" class="btn btn-ghost" onclick="backToQifStep1()">← Назад</button>
            <button type="button" id="qif-commit-btn" class="btn btn-primary" style="flex:1;" onclick="commitQifImport()">
                ✅ Імпортувати в базу
            </button>
        </div>
    `;
}

function backToQifStep1() {
    document.getElementById("qif-step-2").classList.add("hidden");
    document.getElementById("qif-step-1").classList.remove("hidden");
    const btn = document.getElementById("qif-analyze-btn");
    if (btn) {
        btn.disabled = false;
        btn.textContent = "Аналізувати файл →";
    }
}

async function commitQifImport() {
    if (!qifImportState.file) return;

    const btn = document.getElementById("qif-commit-btn");
    btn.disabled = true;
    btn.textContent = "Імпортуємо...";

    const categoryMap = {};
    document.querySelectorAll(".qif-cat-map").forEach((sel) => {
        categoryMap[sel.dataset.key] = sel.value ? Number(sel.value) : null;
    });

    const accountMap = {};
    document.querySelectorAll(".qif-acc-map").forEach((sel) => {
        accountMap[sel.dataset.key] = sel.value ? Number(sel.value) : null;
    });

    const formData = new FormData();
    formData.append("file", qifImportState.file);
    formData.append(
        "target_account_id",
        document.getElementById("qif-target-acc").value,
    );
    formData.append(
        "project_id",
        document.getElementById("qif-project-id").value || "",
    );
    formData.append("category_map_json", JSON.stringify(categoryMap));
    formData.append("account_map_json", JSON.stringify(accountMap));
    formData.append(
        "update_account_balance",
        document.getElementById("qif-update-balance").checked
            ? "true"
            : "false",
    );
    formData.append(
        "skip_duplicate_transfers",
        document.getElementById("qif-dedup-transfers").checked
            ? "true"
            : "false",
    );
    formData.append(
        "import_adjustments",
        document.getElementById("qif-import-adj").checked ? "true" : "false",
    );

    const headers = {
        "X-Telegram-Init-Data": window.Telegram?.WebApp?.initData || "",
    };
    if (state.token) headers["Authorization"] = `Bearer ${state.token}`;

    try {
        const res = await fetch("/api/dashboard/import/qif/commit", {
            method: "POST",
            headers: headers,
            body: formData,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Помилка імпорту");

        closeModal();
        alert(
            `Імпорт завершено!\n` +
                `• Завантажено транзакцій: ${data.imported}\n` +
                `• Пропущено (без мапінгу / службові): ${data.skipped}\n` +
                `• Відсіяно дублікатів переказів: ${data.deduplicated_transfers}`,
        );
        await reloadAllData();
    } catch (err) {
        alert(err.message);
        btn.disabled = false;
        btn.textContent = "✅ Імпортувати в базу";
    }
}
let currencyPeriod = "1m";

async function setCurrencyPeriod(period) {
    currencyPeriod = period;
    document.querySelectorAll(".cur-period-btn").forEach((btn) => {
        const isActive = btn.dataset.period === period;
        btn.classList.toggle("btn-primary", isActive);
        btn.classList.toggle("btn-ghost", !isActive);
    });
    await loadCurrenciesTab();
}

async function syncCurrenciesNow() {
    const btn = document.getElementById("sync-currencies-btn");
    if (btn) {
        btn.disabled = true;
        btn.textContent = "Оновлюємо...";
    }
    try {
        await api("/api/analytics/currencies/sync", { method: "POST" });
        await loadCurrenciesTab();
    } catch (err) {
        alert("Помилка оновлення курсів: " + err.message);
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = "🔄 Оновити зараз";
        }
    }
}

async function loadCurrenciesTab() {
    const grid = document.getElementById("currencies-grid");
    if (!grid) return;

    grid.innerHTML =
        '<div class="card"><p style="color:var(--muted);">Завантаження курсів та графіків...</p></div>';

    try {
        const currencies = await api(
            `/api/analytics/currencies?period=${currencyPeriod}`,
        );
        if (!currencies.length) {
            grid.innerHTML =
                '<div class="card"><p style="color:var(--muted);">Немає іноземних валют у системі.</p></div>';
            return;
        }

        const flags = { USD: "🇺🇸", EUR: "🇪🇺", PLN: "🇵🇱", GBP: "🇬🇧", CHF: "🇨🇭" };

        grid.innerHTML = currencies
            .map((c) => {
                const isUp = c.change_abs > 0;
                const isDown = c.change_abs < 0;
                const badgeClass = isUp
                    ? "badge-red"
                    : isDown
                      ? "badge-green"
                      : "badge-blue";
                const sign = isUp ? "+" : "";
                const updatedDt = parseUtcDate(c.updated_at).toLocaleString(
                    "uk-UA",
                    {
                        day: "2-digit",
                        month: "2-digit",
                        hour: "2-digit",
                        minute: "2-digit",
                    },
                );

                return `
                    <div class="card">
                        <div class="card-header" style="margin-bottom: 10px;">
                            <div style="display:flex; align-items:center; gap:10px;">
                                <span style="font-size:24px;">${flags[c.currency_code] || "💱"}</span>
                                <div>
                                    <div style="font-size:18px; font-weight:700;">${c.currency_code} / UAH</div>
                                    <div style="font-size:12px; color:var(--muted);">Джерело: ${c.source} • ${updatedDt}</div>
                                </div>
                            </div>
                            <div style="text-align:right;">
                                <div style="font-size:22px; font-weight:700;">${c.rate_to_uah.toFixed(4)} ₴</div>
                                <span class="badge ${badgeClass}">${sign}${c.change_abs.toFixed(2)} ₴ (${sign}${c.change_pct}%)</span>
                            </div>
                        </div>
                        <div style="height: 220px; margin-top: 12px;">
                            <canvas id="cur-chart-${c.currency_code}"></canvas>
                        </div>
                    </div>
                `;
            })
            .join("");

        currencies.forEach((c) => {
            const labels = c.history.map((h) => {
                const parts = h.date.split("-");
                return `${parts[2]}.${parts[1]}`;
            });
            const values = c.history.map((h) => h.rate);
            const lineColor = c.change_abs > 0 ? "#EF4444" : "#10B981";
            const fillColor =
                c.change_abs > 0
                    ? "rgba(239, 68, 68, 0.08)"
                    : "rgba(16, 185, 129, 0.08)";

            drawChart(`cur-chart-${c.currency_code}`, {
                type: "line",
                data: {
                    labels: labels.length ? labels : ["Сьогодні"],
                    datasets: [
                        {
                            label: `${c.currency_code} (UAH)`,
                            data: values.length ? values : [c.rate_to_uah],
                            borderColor: lineColor,
                            backgroundColor: fillColor,
                            fill: true,
                            tension: 0.3,
                            pointRadius: values.length > 40 ? 0 : 3,
                            pointHoverRadius: 5,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { display: false },
                        tooltip: {
                            callbacks: {
                                label: (ctx) =>
                                    `${Number(ctx.raw).toFixed(4)} UAH`,
                            },
                        },
                    },
                    scales: {
                        x: { grid: { display: false } },
                        y: {
                            ticks: {
                                callback: (val) =>
                                    Number(val).toFixed(2) + " ₴",
                            },
                        },
                    },
                },
            });
        });
    } catch (err) {
        grid.innerHTML = `<div class="card" style="color:var(--red);">${err.message}</div>`;
    }
}
function toggleMatrixParent(catId) {
    if (collapsedMatrixParents.has(catId)) {
        collapsedMatrixParents.delete(catId);
    } else {
        collapsedMatrixParents.add(catId);
    }
    if (state.categoryMatrix) renderCategoryMatrix(state.categoryMatrix);
}

function isRowHiddenByAncestor(row, rowById) {
    let parentId = row.parent_id;
    while (parentId) {
        if (collapsedMatrixParents.has(parentId)) return true;
        const parent = rowById[parentId];
        parentId = parent ? parent.parent_id : null;
    }
    return false;
}

function renderCategoryMatrix(matrix) {
    const thead = document.getElementById("category-matrix-thead");
    const tbody = document.getElementById("category-matrix-tbody");
    const titleEl = document.getElementById("matrix-table-title");
    if (!thead || !tbody) return;

    const typeLabel = matrix.type === "expense" ? "витрат" : "доходів";
    if (titleEl) {
        titleEl.textContent = `Матриця ${typeLabel} за категоріями (${matrix.year} рік)`;
    }

    const shortMonths = [
        "Січ",
        "Лют",
        "Бер",
        "Кві",
        "Тра",
        "Чер",
        "Лип",
        "Сер",
        "Вер",
        "Жов",
        "Лис",
        "Гру",
    ];

    thead.innerHTML = `
        <tr style="border-bottom: 2px solid var(--border); color: var(--muted); font-size: 12px;">
            <th style="padding: 10px 8px; text-align: left; position: sticky; left: 0; background: var(--surface); z-index: 2; min-width: 190px;">
                Категорія
            </th>
            ${shortMonths
                .map((mName, idx) => {
                    const isCur = idx + 1 === state.month;
                    return `<th style="padding: 10px 6px; ${isCur ? "color: var(--accent); background: var(--accent-soft); border-radius: 8px 8px 0 0;" : ""}">${mName}</th>`;
                })
                .join("")}
            <th style="padding: 10px 8px; color: var(--text);">Разом</th>
            <th style="padding: 10px 8px;">Сер./міс</th>
        </tr>
    `;

    if (!matrix.rows.length) {
        tbody.innerHTML = `<tr><td colspan="15" style="padding: 24px; text-align: center; color: var(--muted);">За ${matrix.year} рік немає даних для відображення.</td></tr>`;
        return;
    }

    const rowById = Object.fromEntries(matrix.rows.map((r) => [r.id, r]));
    const fmtCompact = (val) =>
        val === 0
            ? `<span style="color: #d1d5db;">—</span>`
            : new Intl.NumberFormat("uk-UA", {
                  maximumFractionDigits: 0,
              }).format(Math.round(val));

    const bodyHtml = matrix.rows
        .filter((r) => !isRowHiddenByAncestor(r, rowById))
        .map((r) => {
            const isRoot = r.level === 0;
            const isCollapsed = collapsedMatrixParents.has(r.id);
            const indent = r.level * 18;
            const toggleIcon = r.has_children
                ? `<span style="display:inline-block; width:14px; font-size:11px; color:var(--muted);">${isCollapsed ? "▶" : "▼"}</span>`
                : `<span style="display:inline-block; width:14px;"></span>`;

            const cellsHtml = r.months
                .map((val, idx) => {
                    const isCurMonth = idx + 1 === state.month;
                    // Теплова підсвітка аномалії: для витрат > 120% від середнього по категорії
                    const isSpike =
                        matrix.type === "expense" &&
                        r.avg > 0 &&
                        val > r.avg * 1.2 &&
                        val > 500;

                    let cellStyle = "padding: 9px 6px; white-space: nowrap;";
                    if (isSpike) {
                        cellStyle +=
                            "background: var(--red-soft); color: var(--red); font-weight: 600;";
                    } else if (isCurMonth) {
                        cellStyle += "background: rgba(0, 102, 255, 0.04);";
                    }

                    return `<td style="${cellStyle}">${fmtCompact(val)}</td>`;
                })
                .join("");

            return `
                <tr style="border-bottom: 1px solid var(--border); ${isRoot ? "font-weight: 600;" : "color: #374151;"}">
                    <td style="padding: 9px 8px; text-align: left; position: sticky; left: 0; background: var(--surface); z-index: 1; white-space: nowrap; ${r.has_children ? "cursor: pointer;" : ""}"
                        ${r.has_children ? `onclick="toggleMatrixParent(${r.id})"` : ""}>
                        <span style="padding-left: ${indent}px;">
                            ${toggleIcon} ${r.icon} ${r.name}
                        </span>
                    </td>
                    ${cellsHtml}
                    <td style="padding: 9px 8px; font-weight: 700; white-space: nowrap; background: var(--bg);">
                        ${fmtCompact(r.total)} ₴
                    </td>
                    <td style="padding: 9px 8px; color: var(--muted); white-space: nowrap;">
                        ${fmtCompact(r.avg)} ₴
                    </td>
                </tr>
            `;
        })
        .join("");

    const totalCellsHtml = matrix.monthly_totals
        .map((val, idx) => {
            const isCur = idx + 1 === state.month;
            return `<td style="padding: 11px 6px; white-space: nowrap; ${isCur ? "color: var(--accent);" : ""}">${fmtCompact(val)}</td>`;
        })
        .join("");

    tbody.innerHTML =
        bodyHtml +
        `
        <tr style="background: var(--bg); font-weight: 700; border-top: 2px solid var(--border);">
            <td style="padding: 11px 8px; text-align: left; position: sticky; left: 0; background: var(--bg); z-index: 1;">
                Усього за ${matrix.year} рік
            </td>
            ${totalCellsHtml}
            <td style="padding: 11px 8px; white-space: nowrap;">${fmtCompact(matrix.grand_total)} ₴</td>
            <td style="padding: 11px 8px; color: var(--muted); white-space: nowrap;">${fmtCompact(matrix.grand_avg)} ₴</td>
        </tr>
    `;
}
function renderParetoBlock(pareto) {
    const listEl = document.getElementById("pareto-list");
    const titleEl = document.getElementById("pareto-title");
    const badgeEl = document.getElementById("pareto-80-summary");
    if (!listEl) return;

    const periodLabel = pareto.month
        ? `${UK_MONTHS[pareto.month - 1]} ${pareto.year}`
        : `${pareto.year} рік`;
    if (titleEl) {
        titleEl.textContent = `🔥 Топ пожирачів бюджету — ${periodLabel}`;
    }

    const cats = pareto.categories || [];
    if (!cats.length) {
        if (badgeEl) badgeEl.textContent = "Немає витрат";
        listEl.innerHTML = `<p style="color:var(--muted); font-size:14px; padding:16px 0;">За обраний період витрат не знайдено.</p>`;
        drawChart("paretoChart", {
            type: "bar",
            data: { labels: [], datasets: [] },
            options: { responsive: true, maintainAspectRatio: false },
        });
        return;
    }

    const coreCount = cats.filter((c) => c.is_pareto_80).length;
    if (badgeEl) {
        badgeEl.textContent = `${coreCount} з ${cats.length} категорій = 80% витрат`;
    }

    // Горизонтальна діаграма Топ-8 категорій
    const topChartCats = cats.slice(0, 8);
    drawChart("paretoChart", {
        type: "bar",
        data: {
            labels: topChartCats.map((c) => `${c.icon} ${c.name}`),
            datasets: [
                {
                    label: "Витрати (UAH)",
                    data: topChartCats.map((c) => c.amount_uah),
                    backgroundColor: topChartCats.map((c) =>
                        c.is_pareto_80 ? "#EF4444" : "#0066FF",
                    ),
                    borderRadius: 6,
                },
            ],
        },
        options: {
            indexAxis: "y",
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        label: (ctx) => {
                            const item = topChartCats[ctx.dataIndex];
                            return ` ${fmt(item.amount_uah)} (${item.share_expense_pct}% витрат)`;
                        },
                    },
                },
            },
            scales: {
                x: { grid: { display: false } },
                y: { grid: { display: false } },
            },
        },
    });

    // Інтерактивний список з прогрес-барами
    listEl.innerHTML = cats
        .map((c, idx) => {
            const incHint =
                c.share_income_pct !== null
                    ? ` • <b>${c.share_income_pct}%</b> від доходу`
                    : "";
            const barColor = c.is_pareto_80 ? "var(--red)" : "var(--accent)";

            return `
                <div onclick="openCategoryDrilldown(${c.category_id})"
                     style="padding: 10px 8px; border-bottom: 1px solid var(--border); cursor: pointer; border-radius: 10px; transition: background 0.15s;"
                     onmouseover="this.style.background='var(--bg)'"
                     onmouseout="this.style.background='transparent'">
                    <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px;">
                        <div style="font-weight: 600; font-size: 14px;">
                            <span style="color: var(--muted); font-size: 12px; margin-right: 4px;">#${idx + 1}</span>
                            ${c.icon} ${c.name}
                            ${c.is_pareto_80 ? '<span class="badge badge-red" style="margin-left: 6px; font-size: 10px;">ТОП 80%</span>' : ""}
                        </div>
                        <div style="font-weight: 700; font-size: 14px; white-space: nowrap;">
                            ${fmt(c.amount_uah)}
                        </div>
                    </div>
                    <div style="display: flex; justify-content: space-between; font-size: 12px; color: var(--muted); margin-top: 3px;">
                        <span><b>${c.share_expense_pct}%</b> усіх витрат${incHint}</span>
                        <span>${c.tx_count} оп. → деталі</span>
                    </div>
                    <div class="progress-track" style="height: 6px; margin-top: 6px;">
                        <div class="progress-fill" style="width: ${Math.min(100, c.share_expense_pct)}%; background: ${barColor};"></div>
                    </div>
                </div>
            `;
        })
        .join("");
}

async function openCategoryDrilldown(categoryId) {
    const excludeProj =
        document.getElementById("pnl-exclude-projects")?.checked || false;
    const monthParam = analyticsMode === "month" ? `&month=${state.month}` : "";
    const periodLabel =
        analyticsMode === "month"
            ? `${UK_MONTHS[state.month - 1]} ${state.year}`
            : `${state.year} рік`;

    openModal(`
        <div class="card-header">
            <h3 style="font-size:18px;font-weight:700;">Завантаження деталізації...</h3>
            <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
        </div>
        <p style="color:var(--muted); font-size:14px;">Аналізуємо чеки та магазини...</p>
    `);

    try {
        const data = await api(
            `/api/analytics/top-expenses/${categoryId}/drilldown?year=${state.year}${monthParam}&exclude_projects=${excludeProj}`,
        );

        const subcatsHtml =
            data.subcategories.length > 1
                ? `
                <div style="margin-bottom: 16px;">
                    <div style="font-size: 13px; font-weight: 700; color: var(--muted); margin-bottom: 6px;">Підкатегорії</div>
                    <div style="display: flex; flex-wrap: wrap; gap: 6px;">
                        ${data.subcategories
                            .map(
                                (s) =>
                                    `<span class="badge badge-blue">${s.icon} ${s.name}: ${fmt(s.amount_uah)}</span>`,
                            )
                            .join("")}
                    </div>
                </div>
            `
                : "";

        const merchantsHtml = data.top_merchants.length
            ? data.top_merchants
                  .map(
                      (m) => `
                    <div style="display:flex; justify-content:space-between; padding:7px 0; border-bottom:1px solid var(--border); font-size:13px;">
                        <span>🏪 <b>${m.name}</b> <span style="color:var(--muted);">(${m.count} оп.)</span></span>
                        <b>${fmt(m.amount_uah)}</b>
                    </div>
                `,
                  )
                  .join("")
            : '<p style="color:var(--muted); font-size:13px;">Немає даних по магазинах.</p>';

        const itemsHtml = data.top_items.length
            ? data.top_items
                  .map(
                      (it) => `
                    <div style="display:flex; justify-content:space-between; padding:7px 0; border-bottom:1px solid var(--border); font-size:13px;">
                        <span>🧾 ${it.name} <span style="color:var(--muted);">(${it.count} шт.)</span></span>
                        <b>${fmt(it.amount_uah)}</b>
                    </div>
                `,
                  )
                  .join("")
            : '<p style="color:var(--muted); font-size:13px;">Немає даних по позиціях.</p>';

        openModal(`
            <div class="card-header">
                <div>
                    <h3 style="font-size:18px;font-weight:700;">${data.category_icon} ${data.category_name}</h3>
                    <div style="font-size:12px; color:var(--muted);">${periodLabel} • Усього: <b>${fmt(data.total_uah)}</b></div>
                </div>
                <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
            </div>

            ${subcatsHtml}

            <div style="margin-bottom: 16px;">
                <div style="font-size: 14px; font-weight: 700; margin-bottom: 6px;">Топ магазинів / отримувачів</div>
                ${merchantsHtml}
            </div>

            <div>
                <div style="font-size: 14px; font-weight: 700; margin-bottom: 6px;">Топ конкретних витрат (позицій чеків)</div>
                ${itemsHtml}
            </div>
        `);
    } catch (err) {
        openModal(`
            <div class="card-header">
                <h3 style="font-size:18px;font-weight:700;">Помилка</h3>
                <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
            </div>
            <p style="color:var(--red); font-size:14px;">${err.message}</p>
        `);
    }
}
async function loadUsersTab() {
    const tbody = document.getElementById("users-admin-tbody");
    if (!tbody) return;

    tbody.innerHTML =
        '<tr><td colspan="7" style="padding: 20px; text-align: center; color: var(--muted);">Завантаження списку користувачів...</td></tr>';

    try {
        const users = await api("/api/auth/users");
        if (!users.length) {
            tbody.innerHTML =
                '<tr><td colspan="7" style="padding: 20px; text-align: center; color: var(--muted);">Користувачів не знайдено.</td></tr>';
            return;
        }

        tbody.innerHTML = users
            .map((u) => {
                const isAdmin = u.role === "admin";
                const roleBadge = isAdmin
                    ? '<span class="badge badge-blue">Адмін</span>'
                    : '<span class="badge">Учасник</span>';

                const tgCell = u.telegram_id
                    ? `<code>${u.telegram_id}</code>`
                    : '<span style="color: var(--muted);">Не прив’язано</span>';

                const statusBadge = !u.telegram_id
                    ? '<span class="badge">Не активний</span>'
                    : u.is_bot_blocked
                      ? '<span class="badge badge-red">🔒 Заблоковано</span>'
                      : '<span class="badge badge-green">✅ Активний</span>';

                const actionBtn = !u.telegram_id
                    ? '<span style="font-size: 12px; color: var(--muted);">—</span>'
                    : u.is_bot_blocked
                      ? `<button class="btn btn-primary btn-sm" onclick="setUserBotBlock(${u.id}, false, '${u.name.replace(/'/g, "\\'")}')">🔓 Розблокувати</button>`
                      : `<button class="btn btn-danger btn-sm" onclick="setUserBotBlock(${u.id}, true, '${u.name.replace(/'/g, "\\'")}')">🔒 Заблокувати</button>`;

                return `
                    <tr style="border-bottom: 1px solid var(--border);">
                        <td style="padding: 12px 10px; font-weight: 600;">${u.name}</td>
                        <td style="padding: 12px 10px; color: var(--muted);">${u.email || "—"}</td>
                        <td style="padding: 12px 10px;">${roleBadge}</td>
                        <td style="padding: 12px 10px;">${tgCell}</td>
                        <td style="padding: 12px 10px;">
                            <b>${u.bot_tx_today}</b> / ${u.bot_daily_limit}
                        </td>
                        <td style="padding: 12px 10px;">${statusBadge}</td>
                        <td style="padding: 12px 10px; text-align: right;">${actionBtn}</td>
                    </tr>
                `;
            })
            .join("");
    } catch (err) {
        tbody.innerHTML = `<tr><td colspan="7" style="padding: 20px; text-align: center; color: var(--red);">${err.message}</td></tr>`;
    }
}

async function setUserBotBlock(userId, blockState, userName) {
    const actionLabel = blockState ? "заблокувати" : "розблокувати";
    if (
        !confirm(
            `Ви впевнені, що хочете ${actionLabel} доступ до Telegram-бота для «${userName}»?`,
        )
    ) {
        return;
    }

    try {
        await api(`/api/auth/users/${userId}/bot-block`, {
            method: "PATCH",
            body: JSON.stringify({ is_bot_blocked: blockState }),
        });
        await loadUsersTab();
    } catch (err) {
        alert(err.message);
    }
}

function getBudgetData(override = {}) {
    const cats = (state.overview.categories || []).filter(
        (c) => c.type === "expense",
    );
    const own = {
        ...Object.fromEntries(
            (state.budgets || []).map((b) => [
                b.category_id,
                Number(b.limit_amount),
            ]),
        ),
        ...override,
    };

    const spentOwn = {};
    state.transactions
        .filter((t) => t.type === "expense")
        .forEach((tx) =>
            (tx.items || []).forEach((it) => {
                spentOwn[it.category_id] =
                    (spentOwn[it.category_id] || 0) + Number(it.price || 0);
            }),
        );

    const data = {};
    const calc = (c) => {
        const kids = cats.filter((k) => k.parent_id === c.id).map(calc);
        const sum = (key) => kids.reduce((s, k) => s + k[key], 0);
        const ownLimit = own[c.id] || 0;
        const childLimit = Math.round(sum("limit") * 100) / 100;
        const spent = (spentOwn[c.id] || 0) + sum("spent");
        return (data[c.id] = {
            ownLimit,
            childLimit,
            limit: Math.max(ownLimit, childLimit),
            spent,
            // витрати, які порівнюються з лімітом
            covered: ownLimit > 0 ? spent : sum("covered"),
        });
    };
    const roots = cats.filter((c) => !c.parent_id).map(calc);
    return { cats, data, roots };
}

function renderBudgets() {
    const { cats, data, roots } = getBudgetData();
    const total = (key) => roots.reduce((s, r) => s + r[key], 0);

    const rows = buildCategoryTree(cats)
        .map((c) => {
            const d = data[c.id];
            const pct =
                d.limit > 0 ? Math.min(100, (d.covered / d.limit) * 100) : 0;
            const color =
                d.covered > d.limit
                    ? "var(--red)"
                    : pct > 80
                      ? "var(--amber)"
                      : "var(--accent)";

            let hint = "";
            if (d.childLimit > 0) {
                if (!d.ownLimit) {
                    hint = "Сума лімітів підкатегорій";
                    const outside = d.spent - d.covered;
                    if (outside > 0.005)
                        hint += ` • поза лімітами: ${fmt(outside)}`;
                } else if (d.ownLimit < d.childLimit) {
                    hint = `⚠️ Підкатегорії (${fmt(d.childLimit)}) перевищують ліміт ${fmt(d.ownLimit)}`;
                } else {
                    hint = `Нерозподілено: ${fmt(d.ownLimit - d.childLimit)}`;
                }
            }

            return `
          <div style="padding:12px 0 12px ${c.level * 24}px; border-bottom:1px solid var(--border);">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
              <div style="font-weight:${c.level ? 500 : 700}; font-size:14px;">${c.icon || "📁"} ${c.name}</div>
              <div style="display:flex; align-items:center; gap:8px;">
                <span style="font-size:13px; color:var(--muted);">${fmt(d.spent)} / ${d.limit > 0 ? fmt(d.limit) : "без ліміту"}</span>
                <button class="btn btn-ghost btn-sm" onclick="editBudgetLimit(${c.id})">Змінити</button>
              </div>
            </div>
            ${hint ? `<div style="font-size:12px; color:var(--muted);">${hint}</div>` : ""}
            ${d.limit > 0 ? `<div class="progress-track"><div class="progress-fill" style="width:${pct}%; background:${color};"></div></div>` : ""}
          </div>`;
        })
        .join("");

    document.getElementById("budgets-list").innerHTML = rows
        ? `<div style="font-weight:700; padding-bottom:8px;">Заплановано: ${fmt(total("limit"))} • Витрачено: ${fmt(total("spent"))}</div>${rows}`
        : '<p style="color:var(--muted);font-size:14px;">Категорій витрат ще не створено.</p>';
}
