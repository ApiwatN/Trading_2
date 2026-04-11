const FETCH_INTERVAL = 1500; // fetch every 1.5 seconds
let chart = null;
let candleSeries = null;
let currentSymbol = null;

let allZones = {};
let priceLines = [];

function initChart() {
    try {
        const container = document.getElementById('chart-area');
        if (!container) return;
        
        container.innerHTML = ''; // Clear
        
        chart = LightweightCharts.createChart(container, {
            width: container.clientWidth,
            height: container.clientHeight || 400,
            layout: {
                background: { type: 'solid', color: '#0d1117' }, // Dark Theme
                textColor: '#d1d4dc',
            },
            grid: {
                vertLines: { color: 'rgba(42, 46, 57, 0.2)' },
                horzLines: { color: 'rgba(42, 46, 57, 0.2)' },
            },
            timeScale: {
                timeVisible: true,
            }
        });
        
        candleSeries = chart.addCandlestickSeries({
            upColor: '#10b981',
            downColor: '#f43f5e',
            borderDownColor: '#f43f5e',
            borderUpColor: '#10b981',
            wickDownColor: '#f43f5e',
            wickUpColor: '#10b981',
        });
        
        if (!candleSeries) {
            throw new Error("addCandlestickSeries returned null or undefined!");
        }
        
        // Handle resize
        window.addEventListener('resize', () => {
            if (chart) chart.resize(container.clientWidth, container.clientHeight);
        });
    } catch (e) {
        console.error(e);
        fetch('/api/log_error', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({error: "INIT CHART ERROR: " + e.toString()})
        });
    }
}

function fetchZones() {
    fetch('/api/zones')
        .then(r => r.json())
        .then(data => {
            allZones = data;
            drawZones(); // redraw zones whenever we fetch
        })
        .catch(e => console.error("Error fetching zones", e));
}

function drawZones() {
    if (!candleSeries) return;
    
    // 1. Remove old price lines
    priceLines.forEach(pl => candleSeries.removePriceLine(pl));
    priceLines = [];
    
    if (!currentSymbol || !allZones[currentSymbol]) return;
    
    const showShort = document.getElementById('toggle-short').checked;
    const showMedium = document.getElementById('toggle-medium').checked;
    const showLong = document.getElementById('toggle-long').checked;
    
    const zData = allZones[currentSymbol];
    
    // Helper to draw
    const applyZoneLines = (termData, color, labelPrefix) => {
        if (!termData) return;
        ['support', 'resistance'].forEach(type => {
            const arr = termData[type];
            if (arr && arr.length === 2) {
                // Add Top Line
                priceLines.push(candleSeries.createPriceLine({
                    price: arr[0],
                    color: color,
                    lineWidth: 2,
                    lineStyle: 2, // 2 = Dashed
                    axisLabelVisible: true,
                    title: `${labelPrefix}-${type.substring(0,3).toUpperCase()}`,
                }));
                // Add Bottom Line
                priceLines.push(candleSeries.createPriceLine({
                    price: arr[1],
                    color: color,
                    lineWidth: 2,
                    lineStyle: 2, // 2 = Dashed
                    axisLabelVisible: true,
                    title: `${labelPrefix}-${type.substring(0,3).toUpperCase()}`,
                }));
            }
        });
    };

    // Draw toggled zones
    if (showShort)  applyZoneLines(zData.short_term, '#3b82f6', 'SHT'); // Blue
    if (showMedium) applyZoneLines(zData.medium_term, '#f59e0b', 'MID'); // Orange
    if (showLong)   applyZoneLines(zData.long_term, '#8b5cf6', 'LNG'); // Purple
}

// Map UI to redraw
document.getElementById('toggle-short').addEventListener('change', drawZones);
document.getElementById('toggle-medium').addEventListener('change', drawZones);
document.getElementById('toggle-long').addEventListener('change', drawZones);
document.getElementById('tf-selector').addEventListener('change', updateChart);

function updateChart() {
    if(!currentSymbol) return;
    
    const tf = document.getElementById('tf-selector').value;
    const selectEl = document.getElementById('tf-selector');
    const tfLabel = selectEl.options[selectEl.selectedIndex].text;
    
    fetch(`/api/chart/${currentSymbol}?tf=${tf}`)
    .then(r => r.json())
    .then(data => {
        if (!candleSeries) {
            initChart();
        }

        if(data && data.length > 0) {
            if (data[0].error) {
                console.error("Backend MT5 Error:", data[0].error);
                document.getElementById('current-chart-title').innerText = currentSymbol + ' (MT5 Error)';
                document.getElementById('current-chart-title').style.color = '#f43f5e';
                return;
            }
            try {
                if (!candleSeries) throw new Error("candleSeries is still null after initChart!");
                candleSeries.setData(data);
                if (chart) chart.timeScale().fitContent();
                
                try {
                    drawZones(); 
                } catch (zErr) {
                    console.error("TV Chart Error drawing zones:", zErr);
                    fetch('/api/log_error', {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({error: "ZONE DRAW ERROR: " + zErr.toString()})
                    });
                }
                
                document.getElementById('current-chart-title').innerText = `${currentSymbol} (${tfLabel})`;
                document.getElementById('current-chart-title').style.color = '#fff';
            } catch (err) {
                console.error("TV Chart Error updating data:", err);
                fetch('/api/log_error', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({error: "SET DATA ERROR: " + err.toString() + "\nSymbol: " + currentSymbol + "\nData length: " + data.length})
                });
                document.getElementById('current-chart-title').innerText = currentSymbol + ' (Chart Plot Error)';
                document.getElementById('current-chart-title').style.color = '#f43f5e';
            }
        } else {
            console.error("Empty data for", currentSymbol);
            document.getElementById('current-chart-title').innerText = currentSymbol + ' (No Data)';
            document.getElementById('current-chart-title').style.color = '#f59e0b';
        }
    }).catch(e => {
        console.error("Network or parsing error:", e);
        document.getElementById('current-chart-title').innerText = currentSymbol + ' (Network Error)';
    });
}

function updateDashboard() {
    fetch('/api/data')
        .then(response => response.json())
        .then(data => {
            if (data.status === 'live' && data.state) {
                renderState(data.state);
            }
        })
        .catch(err => console.error("Error fetching dashboard data:", err));
}

let knownSymbols = [];

function renderState(state) {
    const newsEl = document.getElementById("news-indicator");
    if (state.news_freeze) {
        newsEl.textContent = "NEWS FREEZE ACTIVE";
        newsEl.className = "news-indicator freeze";
    } else {
        newsEl.textContent = "TRADING ALLOWED";
        newsEl.className = "news-indicator";
    }

    const contextList = document.getElementById("market-context-list");
    const tabsContainer = document.getElementById("symbol-tabs");
    
    if (state.symbols && Object.keys(state.symbols).length > 0) {
        contextList.innerHTML = '';
        
        const symbolsArray = Object.keys(state.symbols);
        // Init first tab and chart
        if(!currentSymbol && symbolsArray.length > 0) {
           knownSymbols = symbolsArray;
           currentSymbol = knownSymbols[0];
           
           const selectEl = document.getElementById('tf-selector');
           const tfLabel = selectEl.options[selectEl.selectedIndex].text;
           document.getElementById('current-chart-title').innerText = `${currentSymbol} (${tfLabel})`;
           
           buildTabs(knownSymbols, tabsContainer);
           updateChart();
           fetchZones(); // initial fetch for zones
        }
        
        for (const [sym, info] of Object.entries(state.symbols)) {
            let trendClass = 'trend-side';
            if (info.trend === 'UPTREND') trendClass = 'trend-up';
            else if (info.trend === 'DOWNTREND') trendClass = 'trend-down';

            const card = document.createElement('div');
            card.className = 'symbol-card';
            if(sym === currentSymbol) card.style.border = "1px solid rgba(59, 130, 246, 0.8)"; // Highlight active pair
            
            card.innerHTML = `
                <div class="symbol-name">
                    ${sym}
                    <span class="symbol-trend ${trendClass}">${info.trend} ${info.is_strong ? '🔥' : ''}</span>
                </div>
                <div class="symbol-details">
                    <span>ATR: <strong>${info.atr ? info.atr.toFixed(5) : 'N/A'}</strong></span>
                </div>
            `;
            contextList.appendChild(card);
        }
    }

    const tradesList = document.getElementById("active-trades-list");
    if (state.positions && state.positions.length > 0) {
        tradesList.innerHTML = '';
        state.positions.forEach(pos => {
            const card = document.createElement('div');
            card.className = `trade-card ${pos.type === 0 ? 'buy' : 'sell'}`;
            card.innerHTML = `
                <strong>${pos.symbol}</strong> #${pos.ticket} 
                <span style="float:right">${pos.volume} Lot</span><br>
                <span style="color:#94a3b8; font-size:0.8rem">Open: ${pos.price_open} | Profit: ${pos.profit}</span>
            `;
            tradesList.appendChild(card);
        });
    } else {
        tradesList.innerHTML = `<div class="placeholder">No active trades</div>`;
    }
}

function buildTabs(symbols, container) {
    container.innerHTML = '';
    symbols.forEach(sym => {
        const btn = document.createElement('button');
        btn.className = `tab ${sym === currentSymbol ? 'active' : ''}`;
        btn.innerText = sym;
        btn.style.padding = '8px 16px';
        btn.style.marginRight = '8px';
        btn.style.background = sym === currentSymbol ? '#3b82f6' : 'rgba(255,255,255,0.05)';
        btn.style.border = '1px solid rgba(255,255,255,0.1)';
        btn.style.color = '#fff';
        btn.style.borderRadius = '6px';
        btn.style.cursor = 'pointer';
        btn.style.fontFamily = 'inherit';
        btn.style.fontWeight = 'bold';
        
        btn.onclick = () => {
            currentSymbol = sym;
            
            const selectEl = document.getElementById('tf-selector');
            const tfLabel = selectEl.options[selectEl.selectedIndex].text;
            document.getElementById('current-chart-title').innerText = `${currentSymbol} (${tfLabel})`;
            
            buildTabs(symbols, container);
            updateChart(); 
            updateDashboard();
        };
        container.appendChild(btn);
    });
}

// Initial boot
setTimeout(() => {
    initChart();
    updateDashboard(); // fetch list of symbols first
}, 500);

setInterval(updateDashboard, FETCH_INTERVAL);
setInterval(updateChart, 3000); // Fetch new candle data every 3 seconds
setInterval(fetchZones, 60000); // Fetch zones once a minute if AI updates them
