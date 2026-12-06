# Phase 2B.2 chart rulings

## C1. Ichimoku displacement is applied in the chart, by index
The engine returns unshifted values. The chart moves the senkou spans forward and the chikou back by the kijun period (the instance's, else the registry default), by bar index. Points that land outside the bars are dropped; no future bars or time axis are invented, so the cloud ends at the last bar. The legend states this. The legend reads the same displaced values that are drawn.

## C2. The cloud is a primitive on the candles
The fill between senkou A and B is a series primitive attached to the candle series, so it outlives any one indicator and is detached when Ichimoku is removed. It is tinted rise where A is above B and fall where below.

## C3. Supertrend is two series, not one coloured line
Lightweight Charts cannot dash part of one line, so the `value` column is drawn as an up series (solid, rise) and a down series (dashed, fall), each holding only the bars of its direction. The placement table gives the column two `side` parts. The legend reads the whole column and appends "up" or "down" from `direction`, so the cue is shape and text, not colour alone. Consequence: no line joins the two sides at a flip (see KNOWN_LIMITATIONS).
