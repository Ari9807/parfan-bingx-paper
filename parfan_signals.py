def make_chart(symbol, side, candles, levels, rsi1h, rsi5m,
               buy_pct, sell_pct, activity, plus_di, minus_di,
               adx, adx_strength, adx_dominant, adx_alignment):

    view = candles[-45:]
    fig = plt.figure(figsize=(13, 11), facecolor="#050b14")

    cyan = "#00c8ff"
    blue = "#087cff"
    green = "#39e75f"
    red = "#ff414b"
    white = "#f4f7fb"
    muted = "#a9bacb"
    orange = "#ff9d18"

    # Fondo general.
    fig.patch.set_facecolor("#050b14")

    # Encabezado.
    fig.text(0.05, 0.955, "PARFAN", fontsize=27,
             color=white, weight="bold")
    fig.text(0.055, 0.925, "TRADING ENGINE",
             fontsize=12, color=cyan, weight="bold")

    signal_color = green if side == "LONG" else red

    fig.text(0.58, 0.95, "SEÑAL CONFIRMADA",
             fontsize=17, color=white, weight="bold")
    fig.text(0.62, 0.915, "RSI 1H + RSI 5M",
             fontsize=14, color=cyan, weight="bold")

    # Identificación del activo.
    fig.text(0.055, 0.855, symbol,
             fontsize=24, color=white, weight="bold")
    fig.text(0.06, 0.825, "Futuros perpetuos | BingX",
             fontsize=11, color=muted)

    fig.text(0.06, 0.755, side,
             fontsize=27, color=signal_color, weight="bold")

    # Niveles de operación.
    entry = levels["entry"]
    stop = levels["stop"]
    target = levels["target"]

    fig.text(0.06, 0.685, f"ENTRADA:  {entry:.8g} USDT",
             fontsize=14, color=white, weight="bold")
    fig.text(0.06, 0.635, f"STOP LOSS:  {stop:.8g} USDT",
             fontsize=14, color=red, weight="bold")
    fig.text(0.06, 0.585, f"TAKE PROFIT:  {target:.8g} USDT",
             fontsize=14, color=green, weight="bold")
    fig.text(0.06, 0.535, "RIESGO / BENEFICIO: 1 : 4",
             fontsize=13, color=cyan, weight="bold")
    fig.text(0.06, 0.495, "RIESGO POR OPERACIÓN: 0,5%",
             fontsize=12, color=white, weight="bold")

    # Gráfico central.
    ax = fig.add_axes([0.42, 0.49, 0.54, 0.34])
    ax.set_facecolor("#091525")

    x = list(range(len(view)))
    width = 0.62

    for i, c in enumerate(view):
        up = c["close"] >= c["open"]
        color = green if up else red
        lower = min(c["open"], c["close"])
        height = max(abs(c["close"] - c["open"]),
                     levels["entry"] * 0.00001)

        ax.vlines(i, c["low"], c["high"],
                  color=color, linewidth=1.1)
        ax.add_patch(Rectangle(
            (i - width / 2, lower), width, height,
            facecolor=color, edgecolor=color, alpha=0.9
        ))

    closes = [c["close"] for c in candles]
    e8 = ema_series(closes, EMA_FAST)[-len(view):]
    e13 = ema_series(closes, EMA_SLOW)[-len(view):]

    ax.plot(x, e8, color=cyan, linewidth=1.8, label="EMA 8")
    ax.plot(x, e13, color=orange, linewidth=1.8, label="EMA 13")

    ax.axhline(entry, color=white, linestyle="--",
               linewidth=1.3, label="Entrada")
    ax.axhline(stop, color=red, linestyle="--",
               linewidth=1.5, label="Stop Loss")
    ax.axhline(target, color=green, linestyle="--",
               linewidth=1.5, label="Take Profit")

    ax.set_title(f"{symbol} | {side}",
                 color=white, fontsize=13, weight="bold")
    ax.tick_params(colors=muted, labelsize=8)
    ax.grid(color="#26384d", alpha=0.55)
    ax.legend(loc="best", fontsize=8,
              facecolor="#101d2c", labelcolor=white)

    for spine in ax.spines.values():
        spine.set_color(cyan)

    # Panel RSI.
    fig.text(0.06, 0.405, "RSI (14)",
             fontsize=16, color=white, weight="bold")
    fig.text(0.06, 0.365, f"1H: {rsi1h:.1f}",
             fontsize=14, color=cyan, weight="bold")
    fig.text(0.06, 0.325, f"5M: {rsi5m:.1f}",
             fontsize=14, color=cyan, weight="bold")

    # Panel ADX y DMI.
    fig.text(0.37, 0.405, "ADX + DMI (14)",
             fontsize=16, color=white, weight="bold")
    fig.text(0.37, 0.365, f"ADX: {adx:.1f} ({adx_strength})",
             fontsize=12, color=green)
    fig.text(0.37, 0.325, f"+DI: {plus_di:.1f} | -DI: {minus_di:.1f}",
             fontsize=12, color=white)
    fig.text(0.37, 0.285, f"Dominio: {adx_dominant}",
             fontsize=11, color=red if minus_di > plus_di else green)

    # Panel volumen.
    fig.text(0.69, 0.405, "VOLUMEN ESTIMADO",
             fontsize=15, color=white, weight="bold")
    fig.text(0.69, 0.365, f"Comprador: {buy_pct:.1f}%",
             fontsize=12, color=green)
    fig.text(0.69, 0.325, f"Vendedor: {sell_pct:.1f}%",
             fontsize=12, color=red)
    fig.text(0.69, 0.285, f"Actividad: {activity}",
             fontsize=11, color=cyan)

    # Análisis.
    fig.text(0.06, 0.205, "ANÁLISIS TÉCNICO",
             fontsize=17, color=cyan, weight="bold")

    analysis = (
        f"RSI 1H {rsi1h:.1f} | RSI 5M {rsi5m:.1f}. "
        f"ADX {adx:.1f}: {adx_strength}. "
        f"Dominio {adx_dominant}. DMI para {side}: {adx_alignment}."
    )

    fig.text(0.06, 0.155, analysis,
             fontsize=10, color=white, wrap=True)

    # Advertencias y pie.
    fig.text(0.06, 0.085,
             "Revisá RSI en 1M y confirmá manualmente la entrada.",
             fontsize=11, color=cyan, weight="bold")

    fig.text(0.06, 0.045,
             "Niveles estimados. No se ejecutan órdenes. "
             "Volumen estimado por dirección de vela, no agresor real.",
             fontsize=8, color=muted)

    fig.savefig(CHART_FILE, dpi=180,
                facecolor=fig.get_facecolor(),
                bbox_inches="tight", pad_inches=0.2)
    plt.close(fig)
                   
