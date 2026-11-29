<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>FXPulse 15M — Live Forex, Gold & BTC Signal Terminal</title>
  <style>
    :root {
      --bg: #070b14;
      --card: #0f172a;
      --border: #1e293b;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --buy: #10b981;
      --sell: #ef4444;
      --accent: #38bdf8;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: system-ui, -apple-system, sans-serif; }
    body { background: var(--bg); color: var(--text); padding: 20px; }
    .container { max-width: 1140px; margin: 0 auto; }
    header {
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
      gap: 14px; padding-bottom: 18px; border-bottom: 1px solid var(--border); margin-bottom: 20px;
    }
    .brand h1 { font-size: 1.5rem; letter-spacing: -0.5px; }
    .brand h1 span { color: var(--accent); }
    .brand p { color: var(--muted); font-size: 0.88rem; margin-top: 4px; }
    .tg-btn {
      background: #0088cc; color: #fff; text-decoration: none; font-weight: 700;
      padding: 11px 18px; border-radius: 10px; font-size: 0.92rem; display: inline-flex; align-items: center; gap: 8px;
    }
    .stats {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 12px; margin-bottom: 20px;
    }
    .stat-box {
      background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px;
    }
    .stat-box small { color: var(--muted); font-size: 0.78rem; text-transform: uppercase; }
    .stat-box strong { display: block; font-size: 1.35rem; margin-top: 4px; }

    /* Live Chart Section */
    .chart-section {
      background: var(--card); border: 1px solid var(--border); border-radius: 14px;
      padding: 14px; margin-bottom: 24px;
    }
    .chart-bar {
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
      gap: 10px; margin-bottom: 12px;
    }
    .chart-title { font-size: 0.95rem; font-weight: 700; color: var(--text); }
    .chart-title span { color: var(--accent); }
    .pair-tabs { display: flex; flex-wrap: wrap; gap: 6px; }
    .pair-tab {
      background: #090f1d; color: var(--muted); border: 1px solid var(--border);
      padding: 6px 11px; border-radius: 8px; font-size: 0.8rem; font-weight: 700; cursor: pointer;
    }
    .pair-tab:hover, .pair-tab.active {
      background: rgba(56, 189, 248, 0.15); color: var(--accent); border-color: var(--accent);
    }
    #tv_chart_container { height: 430px; width: 100%; border-radius: 10px; overflow: hidden; }

    .grid {
      display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px;
    }
    .card {
      background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 18px;
      transition: transform 0.15s;
    }
    .card:hover { transform: translateY(-2px); border-color: #334155; }
    .card-top { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }
    .pair { font-size: 1.2rem; font-weight: 800; }
    .tf { font-size: 0.75rem; background: #1e293b; color: var(--accent); padding: 3px 8px; border-radius: 6px; margin-left: 6px; }
    .badge {
      padding: 5px 12px; border-radius: 8px; font-weight: 800; font-size: 0.85rem; letter-spacing: 0.5px;
    }
    .badge.BUY { background: rgba(16, 185, 129, 0.16); color: var(--buy); border: 1px solid rgba(16, 185, 129, 0.4); }
    .badge.SELL { background: rgba(239, 68, 68, 0.16); color: var(--sell); border: 1px solid rgba(239, 68, 68, 0.4); }
    .levels { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 14px; }
    .lvl {
      background: #090f1d; border: 1px solid var(--border); border-radius: 9px; padding: 10px;
      cursor: pointer;
    }
    .lvl:hover { border-color: var(--accent); }
    .lvl span { display: block; font-size: 0.74rem; color: var(--muted); }
    .lvl b { font-size: 1.02rem; font-family: ui-monospace, monospace; }
    .lvl.sl b { color: var(--sell); }
    .lvl.tp b { color: var(--buy); }
    .reason { font-size: 0.82rem; color: var(--muted); margin-bottom: 12px; line-height: 1.4; }
    .footer-row {
      display: flex; justify-content: space-between; align-items: center; font-size: 0.78rem;
      color: var(--muted); border-top: 1px solid var(--border); padding-top: 10px; gap: 8px;
    }
    .chart-link-btn {
      background: #1e293b; color: var(--accent); border: none; padding: 4px 10px;
      border-radius: 6px; font-size: 0.76rem; font-weight: 700; cursor: pointer;
    }
    .chart-link-btn:hover { background: #334155; }
    .status-pill { font-weight: 700; padding: 2px 8px; border-radius: 99px; background: #1e293b; color: #e2e8f0; }
    .status-pill.TP1, .status-pill.TP2 { background: rgba(16, 185, 129, 0.2); color: var(--buy); }
    .status-pill.SL { background: rgba(239, 68, 68, 0.2); color: var(--sell); }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div class="brand">
        <h1>FXPulse <span>15M</span> — Live Forex, Gold &amp; BTC Signals</h1>
        <p id="lastUpdated">Scanning 24/7 BTC &amp; London/NY 15M Confluence Setups...</p>
      </div>
      <a class="tg-btn" id="tgChannelBtn" href="https://t.me/FXPulse15MSignals" target="_blank" rel="noopener">
        Instant Telegram Alerts
      </a>
    </header>

    <div class="stats">
      <div class="stat-box"><small>Active Signals</small><strong id="activeCount">0</strong></div>
      <div class="stat-box"><small>Completed Wins (TP1/TP2)</small><strong id="winCount" style="color:var(--buy)">0</strong></div>
      <div class="stat-box"><small>Strategy Timeframe</small><strong>15M Intraday</strong></div>
      <div class="stat-box"><small>Risk : Reward</small><strong>1:2 &amp; 1:3 ATR</strong></div>
    </div>

    <!-- Live TradingView 15M Chart -->
    <section class="chart-section" id="chartSection">
      <div class="chart-bar">
        <div class="chart-title">Live 15M Chart: <span id="activeChartPair">BTC/USD</span></div>
        <div class="pair-tabs" id="pairTabs"></div>
      </div>
      <div id="tv_chart_container"></div>
    </section>

    <div class="grid" id="signalGrid"></div>
  </div>

  <script src="https://s3.tradingview.com/tv.js"></script>
  <script>
    const MY_TELEGRAM_CHANNEL = "https://t.me/FXPulse15MSignals";
    document.getElementById("tgChannelBtn").href = MY_TELEGRAM_CHANNEL;

    const TV_SYMBOLS = {
      "BTC/USD": "COINBASE:BTCUSD",
      "XAU/USD": "OANDA:XAUUSD",
      "EUR/USD": "FX:EURUSD",
      "GBP/USD": "FX:GBPUSD",
      "USD/JPY": "FX:USDJPY",
      "AUD/USD": "FX:AUDUSD",
      "USD/CAD": "FX:USDCAD",
      "GBP/JPY": "FX:GBPJPY"
    };

    let currentPair = "BTC/USD";

    function renderPairTabs() {
      const tabs = document.getElementById("pairTabs");
      tabs.innerHTML = Object.keys(TV_SYMBOLS).map(pair => `
        <button class="pair-tab ${pair === currentPair ? 'active' : ''}" onclick="loadChart('${pair}', false)">
          ${pair}
        </button>
      `).join('');
    }

    function loadChart(pair, shouldScroll = true) {
      if (!TV_SYMBOLS[pair]) return;
      currentPair = pair;
      document.getElementById("activeChartPair").innerText = pair;
      renderPairTabs();

      const container = document.getElementById("tv_chart_container");
      container.innerHTML = "";

      if (typeof TradingView !== "undefined") {
        new TradingView.widget({
          autosize: true,
          symbol: TV_SYMBOLS[pair],
          interval: "15",
          timezone: "Etc/UTC",
          theme: "dark",
          style: "1",
          locale: "en",
          toolbar_bg: "#0f172a",
          enable_publishing: false,
          save_image: false,
          studies: ["MAExp@tv-basicstudies", "RSI@tv-basicstudies"],
          container_id: "tv_chart_container"
        });
      }

      if (shouldScroll) {
        document.getElementById("chartSection").scrollIntoView({ behavior: "smooth" });
      }
    }

    function copyVal(val, el) {
      navigator.clipboard.writeText(val);
      const orig = el.querySelector('b').innerText;
      el.querySelector('b').innerText = 'Copied!';
      setTimeout(() => el.querySelector('b').innerText = orig, 900);
    }

    let firstChartLoaded = false;

    async function loadSignals() {
      try {
        const res = await fetch('./signals.json?t=' + Date.now());
        const data = await res.json();
        document.getElementById('lastUpdated').innerText =
          `Last Cloud Scan: ${data.updated_at || 'Live'} • Click any price box to copy`;

        const list = data.signals || [];
        const active = list.filter(s => s.status === 'ACTIVE').length;
        const wins = list.filter(s => s.status.includes('TP')).length;
        document.getElementById('activeCount').innerText = active;
        document.getElementById('winCount').innerText = wins;

        if (!firstChartLoaded) {
          firstChartLoaded = true;
          const initialPair = (list[0] && TV_SYMBOLS[list[0].pair]) ? list[0].pair : "BTC/USD";
          loadChart(initialPair, false);
        }

        const grid = document.getElementById('signalGrid');
        if (!list.length) {
          grid.innerHTML = `<div class="stat-box" style="grid-column:1/-1">
            Waiting for next 15M high-probability setup...
          </div>`;
          return;
        }

        grid.innerHTML = list.map(s => {
          const stClass = s.status.includes('TP2') ? 'TP2' : s.status.includes('TP1') ? 'TP1' : s.status.includes('SL') ? 'SL' : '';
          const unit = s.pair === 'BTC/USD' ? 'pts' : 'p';
          return `
            <div class="card">
              <div class="card-top">
                <div><span class="pair">${s.pair}</span><span class="tf">${s.timeframe}</span></div>
                <span class="badge ${s.type}">${s.type === 'BUY' ? '▲ BUY' : '▼ SELL'}</span>
              </div>
              <div class="levels">
                <div class="lvl" onclick="copyVal('${s.entry}', this)"><span>ENTRY PRICE</span><b>${s.entry}</b></div>
                <div class="lvl sl" onclick="copyVal('${s.sl}', this)"><span>STOP LOSS (-${s.pips_sl}${unit})</span><b>${s.sl}</b></div>
                <div class="lvl tp" onclick="copyVal('${s.tp1}', this)"><span>TP 1 (+${s.pips_tp1}${unit})</span><b>${s.tp1}</b></div>
                <div class="lvl tp" onclick="copyVal('${s.tp2}', this)"><span>TP 2 (1:3 R:R)</span><b>${s.tp2}</b></div>
              </div>
              <div class="reason">${s.reason} • Strength: <b>${s.confidence}%</b></div>
              <div class="footer-row">
                <span>${s.created_at}</span>
                <button class="chart-link-btn" onclick="loadChart('${s.pair}', true)">📊 Chart</button>
                <span class="status-pill ${stClass}">${s.status}</span>
              </div>
            </div>
          `;
        }).join('');
      } catch (e) {
        if (!firstChartLoaded) {
          firstChartLoaded = true;
          loadChart("BTC/USD", false);
        }
        console.error(e);
      }
    }

    renderPairTabs();
    loadSignals();
    setInterval(loadSignals, 60000);
  </script>
</body>
</html>
