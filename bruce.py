"""
Module Name: Stock Tracker Desktop Application
Description: A real-time desktop stock tracking and charting suite built with Python, PyQt6, and PyQtGraph.
It provides automatic dependency verification, live market data retrieval via yfinance, multi-timeframe 
historical views, customizable price alerts, interactive chart crosshairs, and taskbar integration.
"""

import ctypes
import os
import sys
import subprocess
import importlib.util
import time

REQUIRED_PACKAGES = {
    "PySide6": "pyside6",
    "pyqtgraph": "pyqtgraph",
    "yfinance": "yfinance",
    "pandas": "pandas",
    "numpy": "numpy",
    "pytz": "pytz",
}


def ensure_packages():
    """
    Verifies that all required third-party packages are installed in the current 
    environment, automatically installing any missing dependencies via pip.
    """
    missing = [pip for mod, pip in REQUIRED_PACKAGES.items()
               if importlib.util.find_spec(mod) is None]
    if missing:
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])


ensure_packages()

import numpy as np
import pandas as pd
import yfinance as yf
import pytz
from datetime import datetime, timedelta

from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QMessageBox, QInputDialog, QComboBox
)
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QIcon

import pyqtgraph as pg

TICKER = "ASTS"
UPDATE_INTERVAL = 10_000  # 10 seconds
EST = pytz.timezone("US/Eastern")
VIEWS = ["INTRADAY", "7D", "30D", "6M", "1Y", "ALL"]


def resource_path(relative_path):
    """
    Resolves the absolute path to bundled application resources, ensuring compatibility 
    with both standard execution and PyInstaller bundled environments.
    """
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)


def market_hours_filter(df):
    """
    Converts a pandas DataFrame index to Eastern Standard Time and filters rows 
    to strictly include regular market trading hours (09:30 to 16:00).
    """
    df = df.tz_convert(EST)
    return df.between_time("09:30", "16:00")


def safe_series(col):
    """
    Extracts a standard one-dimensional pandas Series safely from a DataFrame column 
    that might be multi-indexed or formatted as a nested structure.
    """
    return col.iloc[:, 0] if isinstance(col, pd.DataFrame) else col


def safe_float(v):
    """
    Safely converts a numerical or string representation into a float value, 
    returning a default fallback of 0.0 upon any conversion exception.
    """
    try:
        return float(v)
    except Exception:
        return 0.0


def percent_change(new, old):
    """
    Calculates the percentage difference between a new value and an old reference value, 
    safely handling zero divisors.
    """
    old = safe_float(old)
    if old == 0:
        return 0.0
    return ((safe_float(new) - old) / old) * 100


def fmt_pct(v):
    """
    Formats a numeric percentage value into an HTML-styled string with color coding 
    (green for positive, red for negative, neutral gray for zero).
    """
    color = "green" if v > 0 else "red" if v < 0 else "#666"
    return f'<span style="color:{color}">{v:+.2f}%</span>'


def fmt_number(n):
    """
    Formats a large numeric value into a localized, comma-separated string representation.
    """
    try:
        return f"{int(n):,}"
    except:
        return str(n)


def fmt_change(new, old):
    """
    Generates an HTML-formatted absolute price difference and percentage change string 
    with conditional color styling based on upward or downward market movement.
    """
    diff = new - old
    pct = percent_change(new, old)
    color = "green" if diff > 0 else "red" if diff < 0 else "#666"
    return f'<span style="color:{color}">{diff:+.2f} ({pct:+.2f}%)</span>'


def get_price_at_or_before(df, target_time):
    """
    Retrieves the closing stock price from a DataFrame at or immediately preceding 
    a specified target timestamp, adjusted for Eastern time zones.
    """
    if df.empty:
        return None
    idx = df.index
    if idx.tz is None:
        idx = idx.tz_localize(pytz.UTC).tz_convert(EST)
    else:
        idx = idx.tz_convert(EST)
    if target_time.tzinfo is None:
        target_time = EST.localize(target_time)
    valid = df.loc[idx <= target_time]
    valid = valid[valid["Volume"] > 0]
    if valid.empty:
        return None
    return safe_float(valid["Close"].iloc[-1])


class StockApp(QWidget):
    def set_app_icon(self):
        """
        Configures the application window icon, applies a custom Windows AppUserModelID 
        for proper taskbar grouping, and assigns window branding assets safely.
        """
        icon_path = resource_path("shark.ico")

        try:
            myappid = 'ripcord.bruce.stocktracker.v1'
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
        except Exception:
            pass

        try:
            if os.path.exists(icon_path):
                app_icon = QIcon(icon_path)
                self.setWindowIcon(app_icon)
                QApplication.setWindowIcon(app_icon)
            else:
                print(f"Icon not found at: {icon_path}")
        except Exception as e:
            print(f"Icon Error: {e}")

    def __init__(self):
        """
        Initializes the StockApp main window, sets up internal state variables, 
        geometry, application icons, user interface layout, and background refresh timers.
        """
        super().__init__()
        self.set_app_icon()

        self.view_index = 0
        self.data = pd.DataFrame()
        self.alerts = []  # list of floats
        self.last_price = None
        self.open_price = 0.0

        self.setWindowTitle("ASTS Live Stock Tracker")
        self.setStyleSheet("background-color: white;")
        self.setGeometry(200, 100, 1300, 750)

        self.day_change_label = "--"
        self.h1_label = "--"
        self.m30_label = "--"
        self.m10_label = "--"
        self.m5_label = "--"

        self.init_ui()
        self.init_timer()
        self.update_data()

    def init_ui(self):
        """
        Constructs and arranges all user interface components, including statistical side panels, 
        centralized ticker price readouts, alert management controls, and interactive PyQtGraph plots.
        """
        root = QVBoxLayout(self)
        top = QHBoxLayout()

        self.stats_label = QLabel()
        self.stats_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.stats_label.setStyleSheet("font-size: 14px; color: black; padding: 8px;")
        self.stats_label.setFixedWidth(380)

        center = QVBoxLayout()
        self.price_label = QLabel("Loading...")
        self.price_label.setAlignment(Qt.AlignCenter)
        self.price_label.setStyleSheet("font-size: 36px; font-weight: bold;")
        self.sub_label = QLabel("")
        self.sub_label.setAlignment(Qt.AlignCenter)
        self.sub_label.setStyleSheet("font-size: 18px; color: #333;")
        center.addWidget(self.price_label)
        center.addWidget(self.sub_label)

        alerts_layout = QVBoxLayout()
        self.add_alert_btn = QPushButton("Add Alert")
        self.add_alert_btn.clicked.connect(self.add_alert)
        self.alerts_dropdown = QComboBox()
        self.alerts_dropdown.setToolTip("Select alert to delete or edit")
        self.alerts_dropdown.activated.connect(self.edit_alert)
        alerts_layout.addWidget(self.add_alert_btn)
        alerts_layout.addWidget(self.alerts_dropdown)
        alerts_layout.setAlignment(Qt.AlignRight)

        top.addWidget(self.stats_label)
        top.addLayout(center, stretch=1)
        top.addLayout(alerts_layout)
        root.addLayout(top)

        graph_layout = QHBoxLayout()
        self.prev_btn = QPushButton("◀")
        self.prev_btn.setFixedWidth(60)
        self.prev_btn.setStyleSheet("font-size: 28px; font-weight: bold;")
        self.prev_btn.clicked.connect(self.prev_view)
        self.next_btn = QPushButton("▶")
        self.next_btn.setFixedWidth(60)
        self.next_btn.setStyleSheet("font-size: 28px; font-weight: bold;")
        self.next_btn.clicked.connect(self.next_view)

        self.chart = pg.PlotWidget()
        self.chart.setBackground("white")
        self.chart.setMinimumHeight(400)
        self.chart.showGrid(x=True, y=True, alpha=0.3)
        self.chart.getAxis("left").setPen(pg.mkPen("black", width=2))
        self.chart.getAxis("bottom").setPen(pg.mkPen("black", width=2))
        self.chart.getAxis("left").setTextPen(pg.mkPen("black"))
        self.chart.getAxis("bottom").setTextPen(pg.mkPen("black"))

        graph_layout.addWidget(self.prev_btn)
        graph_layout.addWidget(self.chart, stretch=1)
        graph_layout.addWidget(self.next_btn)
        root.addLayout(graph_layout)

        self.view_label = QLabel(VIEWS[self.view_index])
        self.view_label.setAlignment(Qt.AlignCenter)
        self.view_label.setStyleSheet("font-size: 16px;")
        root.addWidget(self.view_label)

        self.vline = pg.InfiniteLine(angle=90, movable=False)
        self.hline = pg.InfiniteLine(angle=0, movable=False)
        self.chart.addItem(self.vline, ignoreBounds=True)
        self.chart.addItem(self.hline, ignoreBounds=True)
        self.proxy = pg.SignalProxy(
            self.chart.scene().sigMouseMoved, rateLimit=60, slot=self.on_hover
        )

    def init_timer(self):
        """
        Initializes and starts the periodic background timer responsible for triggering 
        regular data fetches and UI updates at configured intervals.
        """
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_data)
        self.timer.start(UPDATE_INTERVAL)

    def update_data(self):
        """
        Fetches fresh historical and intraday financial market data for the active view 
        from Yahoo Finance with retry logic, sanitizing column structures before refreshing the UI.
        """
        view = VIEWS[self.view_index]
        df = pd.DataFrame()
        max_attempts = 10
        attempts = 0

        while df.empty:
            attempts += 1
            if view == "INTRADAY":
                df = yf.download(TICKER, period="1d", interval="1m", progress=False)
                if not df.empty:
                    df = market_hours_filter(df)
                self.open_price = 0.0
                ticker_info = yf.Ticker(TICKER).history(period="1d", interval="1d")
                if not ticker_info.empty:
                    self.open_price = safe_float(ticker_info["Open"].iloc[0])
            elif view == "7D":
                df = yf.download(TICKER, period="7d", interval="5m", progress=False)
            elif view == "30D":
                df = yf.download(TICKER, period="1mo", interval="30m", progress=False)
            elif view == "6M":
                df = yf.download(TICKER, period="6mo", interval="1d", progress=False)
            elif view == "1Y":
                df = yf.download(TICKER, period="1y", interval="1d", progress=False)
            else:
                df = yf.download(TICKER, period="max", interval="1wk", progress=False)

            if not df.empty:
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                    for col in ["Close", "Open", "High", "Low", "Volume"]:
                        if col in df.columns and hasattr(df[col], "columns") and TICKER in df[col].columns:
                            df[col] = df[col][TICKER]

            if attempts >= max_attempts or not df.empty:
                break
            time.sleep(1)

        if not df.empty:
            self.data = df.loc[:, ~df.columns.duplicated()]
            self.update_ui()

    def update_trend_labels(self):
        """
        Calculates performance metrics and price changes across various rolling time intervals 
        (Day, 1 Hour, 30 Min, 10 Min, 5 Min) relative to the latest market price.
        """
        now = datetime.now(EST)
        latest_price = safe_float(self.data["Close"].iloc[-1]) if not self.data.empty else 0.0
        open_price = self.open_price if self.open_price > 0 else latest_price
        day_open_time = datetime.combine(now.date(), datetime.strptime("09:30", "%H:%M").time())
        day_price = get_price_at_or_before(self.data, day_open_time)
        self.day_change_label = fmt_change(latest_price, day_price if day_price is not None else open_price)

        intervals = {"h1": 60, "m30": 30, "m10": 10, "m5": 5}
        for attr, minutes in intervals.items():
            price_then = get_price_at_or_before(self.data, now - timedelta(minutes=minutes))
            setattr(self, f"{attr}_label",
                    fmt_change(latest_price, price_then if price_then is not None else latest_price))

    def update_ui(self):
        """
        Refreshes the graphical chart rendering, processes any triggered price alert thresholds 
        with popup notifications, and updates all numerical text readouts across the user interface.
        """
        self.chart.clear()
        self.update_trend_labels()

        close = safe_series(self.data["Close"])
        volume = safe_series(self.data["Volume"])
        prices = close.values
        latest = safe_float(prices[-1])

        triggered = []
        for a in self.alerts:
            if self.last_price is not None and ((self.last_price < a <= latest) or (self.last_price > a >= latest)):
                old_flags = self.windowFlags()
                self.setWindowFlags(old_flags | Qt.WindowStaysOnTopHint)
                self.show()
                self.raise_()
                self.activateWindow()
                QMessageBox.information(self, "PRICE ALERT", f"{TICKER} crossed ${a:.2f}")
                triggered.append(a)
                self.setWindowFlags(old_flags)
                self.show()

        for a in triggered:
            self.alerts.remove(a)
        self.last_price = latest

        if not self.data.empty:
            x_times = self.data.index
            if x_times.tz is None:
                x_times = x_times.tz_localize(pytz.UTC).tz_convert(EST)
            else:
                x_times = x_times.tz_convert(EST)
            x_vals = np.arange(len(prices))
            self.chart.plot(x=x_vals, y=prices, pen=pg.mkPen("black", width=2))
            hi, lo = prices.max(), prices.min()
            self.chart.addLine(y=hi, pen=pg.mkPen("green", style=Qt.DashLine))
            self.chart.addLine(y=lo, pen=pg.mkPen("red", style=Qt.DashLine))

            ax = self.chart.getAxis("bottom")
            view = VIEWS[self.view_index]
            if view == "INTRADAY":
                labels = [t.strftime("%H:%M") for t in x_times]
            elif view in ["7D", "30D"]:
                labels = [t.strftime("%m-%d") for t in x_times]
            elif view in ["6M", "1Y"]:
                labels = [t.strftime("%b %Y") for t in x_times]
            else:
                labels = [t.strftime("%Y") for t in x_times]

            step = max(1, len(x_vals) // 10)
            ticks = [(i, label) for i, label in zip(x_vals[::step], labels[::step])]
            ax.setTicks([ticks])

        self.price_label.setText(f"{TICKER}  ${latest:.2f}")
        self.sub_label.setText(f"High: {hi:.2f} | Low: {lo:.2f}")
        self.view_label.setText(VIEWS[self.view_index])
        self.stats_label.setText(f"""
            <b>PRICE TRENDS</b><br>
            Day: {self.day_change_label}<br>
            1 Hour: {self.h1_label}<br>
            30 Min: {self.m30_label}<br>
            10 Min: {self.m10_label}<br>
            5 Min: {self.m5_label}<br><br>
            <b>VOLUME</b>: {fmt_number(volume.sum())}
            """)
        self.alerts_dropdown.clear()
        self.alerts_dropdown.addItems([f"${a:.2f}" for a in self.alerts])

    def add_alert(self):
        """
        Prompts the user via a dialog input to specify a new price target alert threshold, 
        adding and sorting it within the active alerts collection.
        """
        val, ok = QInputDialog.getDouble(self, "Add Alert", "Enter price to alert at:", decimals=2)
        if ok:
            self.alerts.append(val)
            self.alerts.sort()
            self.update_ui()

    def edit_alert(self, index):
        """
        Provides options to modify or delete an existing price alert selected from the dropdown menu.
        """
        if index < 0 or index >= len(self.alerts): return
        current_val = self.alerts[index]
        choice, ok = QInputDialog.getItem(self, "Alert Options", f"Modify alert ${current_val:.2f}?",
                                            ["Delete", "Edit"], 0, False)
        if ok:
            if choice == "Delete":
                self.alerts.pop(index)
            elif choice == "Edit":
                new_val, ok2 = QInputDialog.getDouble(self, "Edit Alert", "Enter price:", value=current_val, decimals=2)
                if ok2: self.alerts[index] = new_val
            self.alerts.sort()
            self.update_ui()

    def on_hover(self, event):
        """
        Tracks mouse motion coordinates across the plot scene to dynamically reposition 
        the crosshair grid intersection lines (vline and hline).
        """
        pos = event[0]
        if self.chart.sceneBoundingRect().contains(pos):
            mouse = self.chart.plotItem.vb.mapSceneToView(pos)
            self.vline.setPos(mouse.x())
            self.hline.setPos(mouse.y())

    def prev_view(self):
        """
        Transitions the chart view index backward through available historical timeframes 
        and updates data accordingly.
        """
        if self.view_index > 0:
            self.view_index -= 1
            self.update_data()
        self.update_nav_buttons()

    def next_view(self):
        """
        Transitions the chart view index forward through available historical timeframes 
        and updates data accordingly.
        """
        if self.view_index < len(VIEWS) - 1:
            self.view_index += 1
            self.update_data()
        self.update_nav_buttons()

    def update_nav_buttons(self):
        """
        Enables or disables navigation arrow buttons based on boundary limits of the views list.
        """
        self.prev_btn.setEnabled(self.view_index > 0)
        self.next_btn.setEnabled(self.view_index < len(VIEWS) - 1)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = StockApp()
    win.show()
    sys.exit(app.exec())