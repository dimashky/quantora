# AI-Powered Financial Market Research Terminal
## Product Vision, Requirements & Development Roadmap

**Version:** 1.2  
**Platform:** macOS Desktop  
**Architecture:** Local-first, hardware-adaptive, multi-model AI  
**Minimum target hardware:** Apple Silicon with 16 GB unified memory  
**Recommended hardware:** Apple Silicon with 18–24 GB unified memory  
**Primary development machine:** Apple M5 Pro — 24 GB  
**Secondary compatibility target:** Apple M3 Pro — 18 GB  
**Primary forecasting model:** Official Kronos-base  
**Primary reasoning provider:** OpenAI  
**Target monthly operating budget:** $25, excluding existing subscriptions and optional premium market data.

---

# 1. Product Overview

The objective is to build a powerful desktop application for financial market research, combining artificial intelligence, quantitative analysis, technical indicators, statistical models, historical market data, and financial knowledge.

The application should operate primarily on the user's local machine, utilizing Apple Silicon's CPU, GPU, and unified memory instead of relying on expensive cloud infrastructure.

The application should not depend on a single AI model. Instead, it should orchestrate multiple specialized models and analytical engines, each responsible for a particular aspect of financial market research.

OpenAI models should act as the central reasoning and interpretation layer, while specialized financial models perform numerical forecasting and quantitative analysis locally.

Official Kronos will serve as the primary financial candlestick forecasting model, supported by alternative forecasting models, statistical methods, technical indicators, and volume analysis.

The application must be hardware-adaptive. It should operate efficiently on Apple Silicon Macs with as little as 16 GB of unified memory, while taking advantage of additional resources when available.

The long-term vision is to create a personal, intelligent financial research terminal inspired by TradingView and Bloomberg Terminal, enhanced with multi-model artificial intelligence.

The application is intended for market research, education, financial analysis, and historical simulation. Automated trading, brokerage integration, and real-money order execution are outside its scope.

---

# 2. Core Objectives

The application should:

- Provide comprehensive financial market analysis.
- Combine multiple specialized AI models.
- Understand market behaviour beyond simple price movements.
- Analyse relationships between price and trading volume.
- Investigate historical bull traps, bear traps, and false breakouts.
- Generate probabilistic price and volume forecasts.
- Analyse technical indicators across multiple timeframes.
- Understand company fundamentals and financial news.
- Validate AI-generated forecasts against actual historical outcomes.
- Maintain a private, continuously growing financial research database.
- Minimize recurring infrastructure and AI costs.
- Support Apple Silicon machines with 16 GB of unified memory or more.
- Automatically adapt to available hardware resources.
- Provide understandable, evidence-based explanations.
- Remain useful without an internet connection.
- Track the accuracy and limitations of its analytical models over time.

---

# 3. Product Principles

## 3.1 Local-first architecture

The user's machine should be responsible for most computational workloads.

The application should locally perform:

- Historical data storage.
- Technical indicator calculations.
- Statistical analysis.
- Financial model inference.
- Volume analysis.
- Pattern recognition.
- Historical simulations.
- Model evaluation.
- Document processing.
- Research history management.

Cloud services should only be used when they provide meaningful additional value, particularly for advanced AI reasoning and external data synchronization.

No dedicated cloud server, managed database, or GPU hosting should be required.

## 3.2 Hardware-adaptive architecture

The application must not assume that every user has a powerful Mac with large amounts of memory.

It should automatically adapt its execution strategy based on:

- Total unified memory.
- Current memory pressure.
- Available CPU resources.
- Available GPU resources.
- Active analytical workloads.
- Other running applications.
- Model memory requirements.
- User-selected performance preferences.

Machines with limited memory should execute workloads more conservatively rather than disabling core analytical capabilities.

For example, a 16 GB Mac may execute forecasting models sequentially, while a 24 GB Mac may execute selected models concurrently when sufficient resources are available.

Supporting lower-memory devices must be a core design requirement from the beginning.

## 3.3 Multiple specialized models

No individual model should be considered capable of understanding the entire financial market.

Different models should analyse different aspects of the same market conditions.

The application should combine, compare, and evaluate their findings.

Agreement between multiple models should not automatically be interpreted as proof that their forecasts are correct.

## 3.4 Official and maintainable dependencies

The application should prioritize official model implementations and established, maintainable dependencies.

Before adopting a model or library, consider:

- Maintenance activity.
- Community adoption.
- Documentation quality.
- Licensing.
- Compatibility with Apple Silicon.
- Memory requirements.
- Reliability.
- Ease of replacement.
- Long-term maintenance costs.

Unofficial ports and experimental forks should not become critical dependencies without a documented justification.

## 3.5 Evidence-based intelligence

Every AI-generated conclusion should be supported by identifiable evidence.

The application should distinguish between:

- Actual market data.
- Calculated indicators.
- Historical observations.
- Model-generated forecasts.
- Statistical estimates.
- AI interpretations.
- Unverified assumptions.

The system must never present a forecast as a guaranteed outcome.

## 3.6 Explainability

The application should explain why it reached a particular conclusion.

Instead of simply stating that market conditions appear positive or negative, it should explain whether this interpretation is supported by:

- Price momentum.
- Trading volume.
- Historical patterns.
- Forecasting models.
- Technical indicators.
- Fundamental conditions.
- Broader market behaviour.

Conflicting evidence and missing information must also be presented.

## 3.7 Cost efficiency

The application should maximize local processing and minimize unnecessary OpenAI API usage.

Expensive reasoning models should only be used when simpler analytical methods are insufficient.

## 3.8 Accuracy before optimization

Model correctness, forecasting reliability, and application stability should take priority over inference speed.

Performance optimizations should be introduced only after establishing a reliable baseline and measuring actual bottlenecks.

---

# 4. High-Level Application Architecture

The application should consist of the following major systems:

| System | Responsibility |
|---|---|
| Desktop Application | User interface and research workspaces |
| Market Data Manager | Data collection and synchronization |
| Local Financial Database | Historical and analytical data storage |
| Technical Analysis Engine | Indicators, trends and momentum |
| Volume Analysis Engine | Market participation and volume behaviour |
| Statistical Analysis Engine | Numerical analysis and historical relationships |
| AI Forecasting Engine | Execution of specialized forecasting models |
| Pattern Recognition Engine | Identification of historical market patterns |
| Fundamental Analysis Engine | Company financial information |
| Sentiment Engine | Financial news and market sentiment |
| AI Orchestrator | Coordination of research tasks and models |
| Research Validator | Evidence and research quality verification |
| Historical Simulation Engine | Evaluation against historical outcomes |
| Research Memory | Previous reports, forecasts and findings |
| Hardware Detector | Identification of available system resources |
| Resource Manager | CPU, GPU and memory management |
| Model Scheduler | Controlled execution of local AI models |
| Cost Manager | OpenAI usage and financial data expenses |

Each system should have a clear responsibility and should be independently replaceable or extendable.

The application should avoid unnecessary microservices and distributed infrastructure. A modular local application is sufficient for the initial product.

The Resource Manager and Model Scheduler must be shared components used by every analytical engine that performs resource-intensive operations.

---

# 5. Artificial Intelligence Strategy

The application should use a hybrid architecture consisting of specialized local models and cloud-based reasoning models.

## 5.1 Model ecosystem

| Model or Engine | Responsibility | Execution |
|---|---|---|
| Official Kronos | Candlestick and volume forecasting | Local |
| Chronos | Independent time-series forecasting | Local |
| TimesFM | Alternative time-series forecasting | Local |
| XGBoost | Indicator-based machine learning experiments | Local |
| LightGBM | Alternative numerical machine learning | Local |
| FinBERT | Financial news sentiment analysis | Local |
| GARCH | Volatility modelling | Local |
| Statistical Models | Forecasting baselines and statistical analysis | Local |
| Local Embedding Models | Financial document search | Local |
| OpenAI Lightweight Models | Classification, extraction and routing | Cloud |
| OpenAI Reasoning Models | Advanced research and evidence synthesis | Cloud |

Official Kronos is the confirmed primary forecasting model.

Other models are candidates rather than mandatory dependencies. They should be introduced incrementally and retained only if they provide measurable analytical value.

Model selection must consider runtime memory consumption as well as forecasting accuracy.

## 5.2 Official Kronos

Official repository:

https://github.com/shiyu-coder/Kronos

Kronos is a specialized financial foundation model designed to analyse and forecast financial candlestick sequences.

It will serve as the primary AI forecasting engine.

### Initial model configuration

| Configuration | Selection |
|---|---|
| Implementation | Official Kronos |
| Model | Kronos-base |
| Parameters | Approximately 102.3 million |
| Framework | PyTorch |
| Primary acceleration | Apple Metal Performance Shaders (MPS) |
| Fallback execution | CPU |
| Execution environment | Local |
| Model weights | Official Hugging Face checkpoints |
| Quantization | Not required initially |
| Fine-tuning | Future research phase |

Official model weights:

https://huggingface.co/NeoQuasar/Kronos-base

Official tokenizer:

https://huggingface.co/NeoQuasar/Kronos-Tokenizer-base

### Input data

Kronos should receive:

- Open price.
- High price.
- Low price.
- Close price.
- Trading volume.
- Trading turnover, when available.
- Historical timestamps.

Reliable historical volume should be required whenever research involves volume-dependent interpretations.

If volume is missing or unreliable, the application must communicate this limitation rather than silently treating the data as complete.

### Expected capabilities

Kronos should be used to:

- Generate possible future candlestick sequences.
- Forecast price and volume sequences.
- Investigate historical market behaviour.
- Generate multiple probabilistic forecast samples.
- Compare predictions across different historical periods.
- Evaluate performance across different assets and market conditions.

The application should generate distributions of possible outcomes rather than relying exclusively on a single forecast.

### Forecast visualization

Kronos outputs should be visualized through:

- Forecasted candlesticks.
- Multiple possible forecast paths.
- Median forecast paths.
- Forecast ranges.
- Historical forecasts compared with actual outcomes.
- Forecast uncertainty.
- Forecasted volume.

Forecast sample distributions must not be presented as calibrated real-world probabilities unless historical evaluation supports that interpretation.

### Integration requirements

The application must:

- Use the official Kronos implementation.
- Pin compatible dependencies and model versions.
- Prefer PyTorch MPS when supported.
- Provide CPU fallback when MPS operations fail or are unavailable.
- Benchmark CPU and GPU inference.
- Measure actual runtime memory consumption.
- Support configurable forecast batch sizes.
- Support sequential execution of forecast samples.
- Store forecast configurations for reproducibility.
- Load Kronos only when needed.
- Release model resources when they are no longer required.
- Integrate Kronos through a common forecasting interface.

The unofficial Kronos-MLX implementation must not be included in the initial architecture or development roadmap.

Alternative inference implementations may be reconsidered only if official Kronos becomes a measured performance bottleneck and their correctness, maintenance, and licensing have been verified.

### Lower-memory compatibility

Kronos-base should remain the default model across supported hardware profiles if benchmarks confirm its suitability.

Official Kronos-small and Kronos-mini may be provided as optional lightweight alternatives.

The application must not silently switch to a smaller model, because changing the model may affect forecasting quality.

Any automatic model substitution must follow the user's configured preferences and be clearly recorded in the research results.

## 5.3 Alternative forecasting models

The system should eventually support additional forecasting models, including Chronos and TimesFM.

Their purpose is to:

- Provide independent forecasting approaches.
- Compare different model architectures.
- Investigate disagreement between forecasting methods.
- Measure whether combined forecasts improve historical accuracy.
- Reduce dependence on a single model.

The initial implementation should integrate only one alternative model alongside Kronos.

The application must not require all installed forecasting models to remain loaded simultaneously.

Models should be downloaded, installed, loaded, and executed independently.

## 5.4 Indicator-based machine learning

Kronos primarily learns from historical financial sequences. It does not directly accept arbitrary technical indicators through its standard pretrained interface.

Separate machine learning models should therefore be considered for explicitly analysing engineered financial features.

Potential features include:

- RSI.
- MACD.
- Moving averages.
- Relative volume.
- Historical returns.
- Volatility.
- Money flow.
- Support and resistance.
- Market regime.
- Correlations.
- Financial ratios.

XGBoost and LightGBM are potential candidates.

Training and evaluation must use properly separated historical datasets.

Large-scale local model training should not be an MVP requirement.

## 5.5 OpenAI integration

OpenAI should serve as the primary general-purpose intelligence layer.

Its responsibilities should include:

- Understanding user questions.
- Planning research workflows.
- Selecting appropriate analytical tools.
- Interpreting model outputs.
- Comparing conflicting evidence.
- Understanding financial documents.
- Summarizing market news.
- Explaining market conditions.
- Generating structured research reports.
- Identifying missing information.
- Communicating uncertainty.

The application should support multiple OpenAI models with configurable capabilities and costs.

Lightweight models should handle simple tasks, while more capable reasoning models should be reserved for complex research.

Programmatic application integration should use supported OpenAI APIs with separate billing and usage controls.

**Amendment (Phase 4).** Two backends ship. The OpenAI API key is the default and is billed separately, with dollar caps. Sign-in with a ChatGPT subscription is an opt-in second backend: it uses the plan, has no dollar cost, and is capped by requests and tokens (see `docs/superpowers/rulings/2026-12-09-phase4e-rulings.md`). Model calls use LangChain's `ChatOpenAI` behind Quantora's own fixed pipeline. Fundamentals, news and financial-document reading stay out until a later phase.

The existing ChatGPT subscription may be used separately for manual research and development assistance.

The application must not rely on unofficial ChatGPT session tokens or unsupported authentication mechanisms.

A large general-purpose local LLM is not required. This is an important architectural decision that makes supporting 16 GB machines more practical.

## 5.6 Model routing and independence

Every model should be independently manageable.

The application should support:

- Installing and updating models.
- Enabling and disabling models.
- Replacing models.
- Configuring execution settings.
- Selecting supported CPU or GPU execution.
- Comparing model performance.
- Monitoring memory and execution time.
- Unloading models.
- Scheduling model execution.
- Selecting model variants.

A common model interface should prevent the rest of the application from depending on a particular forecasting framework.

---

# 6. Multi-Agent Orchestration

The application should have an intelligent research orchestration system.

Instead of asking one large language model to perform every task, research should be divided into specialized responsibilities.

## 6.1 Research Manager

Responsible for:

- Understanding the research question.
- Determining required information.
- Creating a research execution plan.
- Selecting appropriate analytical engines.
- Coordinating specialist agents.
- Collecting and organizing findings.
- Identifying missing information.
- Requesting additional analysis when justified.
- Enforcing resource and cost limits.

## 6.2 Technical Analyst

Responsible for:

- Technical indicators.
- Trend analysis.
- Momentum.
- Support and resistance.
- Chart patterns.
- Multi-timeframe analysis.

## 6.3 Volume Analyst

Responsible for:

- Trading volume.
- Relative volume.
- Volume anomalies.
- Price and volume divergence.
- Volume-supported breakouts.
- Money flow.
- Historical false breakouts.
- Potential bull and bear traps.

## 6.4 Forecasting Analyst

Responsible for:

- Official Kronos execution.
- Alternative forecasting model execution.
- Generating forecast scenarios.
- Comparing forecasting results.
- Measuring model disagreements.
- Explaining forecast uncertainty.
- Reviewing historical model accuracy.

The Forecasting Analyst must request model execution through the Model Scheduler instead of loading models directly.

## 6.5 Fundamental Analyst

Responsible for:

- Company financial statements.
- Revenue and earnings.
- Profitability.
- Debt.
- Cash flow.
- Financial ratios.
- Valuation metrics.
- Historical business performance.

## 6.6 Sentiment Analyst

Responsible for:

- Financial news.
- Company announcements.
- Earnings reports.
- Economic events.
- Positive and negative sentiment.
- Changes in market narrative.

## 6.7 Risk Analyst

Responsible for:

- Volatility.
- Historical drawdowns.
- Market instability.
- Correlation risks.
- Liquidity conditions.
- Forecast uncertainty.
- Historical downside scenarios.

## 6.8 Market Context Analyst

Responsible for understanding the wider market environment:

- Market indices.
- Sector performance.
- Interest rates.
- Inflation.
- Economic conditions.
- Commodities.
- Currency movements.
- Cross-asset relationships.

## 6.9 Research Validator

Responsible for critically reviewing analytical findings.

It should identify:

- Unsupported conclusions.
- Contradictory information.
- Missing data.
- Outdated information.
- Excessive confidence.
- Potential historical data leakage.
- Unreliable forecasts.
- Correlated evidence presented as independent confirmation.

## 6.10 Report Generator

Responsible for combining validated findings into a readable financial research report.

Not every agent requires a separate OpenAI API request.

Whenever possible, agents should operate through deterministic calculations, local models, and structured workflows.

The orchestration system must support both sequential and parallel execution.

The Resource Manager should determine which execution strategy is appropriate based on current hardware conditions.

---

# 7. Core Analytical Capabilities

## 7.1 Supported financial markets

The application should eventually support:

- Stocks.
- ETFs.
- Market indices.
- Cryptocurrencies.
- Commodities.
- Forex.

Initial development should focus on a limited market scope, preferably US equities and historical cryptocurrency datasets.

Additional markets should be introduced when reliable and appropriately licensed data is available.

## 7.2 Supported timeframes

The application should eventually support:

- 1 minute.
- 5 minutes.
- 15 minutes.
- 30 minutes.
- 1 hour.
- 4 hours.
- Daily.
- Weekly.
- Monthly.

Availability depends on market data providers, historical coverage, and data quality.

## 7.3 Technical analysis

The application should provide a comprehensive technical indicator engine.

### Trend indicators

- SMA.
- EMA.
- MACD.
- ADX.
- Supertrend.
- Ichimoku Cloud.

### Momentum indicators

- RSI.
- Stochastic RSI.
- Stochastic Oscillator.
- Rate of Change.
- CCI.
- Williams %R.

### Volatility indicators

- ATR.
- Bollinger Bands.
- Historical volatility.
- Keltner Channels.

### Volume indicators

- OBV.
- VWAP.
- Relative Volume.
- Money Flow Index.
- Accumulation/Distribution.
- Chaikin Money Flow.

The application should understand that many indicators use similar underlying information and must not count them as fully independent evidence.

Indicator calculations should be incremental and cached where appropriate to avoid repeatedly processing unnecessary historical data.

## 7.4 Volume analysis and market traps

Volume analysis is a core product requirement.

Price movement alone is insufficient for understanding market participation.

The application should investigate:

- Whether volume supports a price movement.
- Whether a breakout has meaningful market participation.
- Whether rising prices coincide with declining volume.
- Whether falling prices coincide with unusual volume.
- Whether volume differs significantly from historical conditions.
- Whether previous breakouts subsequently failed.
- Whether volume indicators contradict observed price movements.

Potential market situations include:

- Bull traps.
- Bear traps.
- False breakouts.
- Volume divergence.
- Accumulation-like patterns.
- Distribution-like patterns.
- Liquidity-related anomalies.

For example, a historical price breakout accompanied by weak relative volume may indicate limited participation. However, this does not prove that the breakout will fail.

The application must explain available evidence and its limitations instead of presenting patterns as confirmed future outcomes.

Volume analysis must operate independently of Kronos so the research system can compare explicit volume calculations with model-generated forecasts.

## 7.5 Market microstructure

Future versions should support additional market information where reliable data becomes available.

Examples include:

- Order book depth.
- Bid and ask spreads.
- Trading imbalance.
- Volume profiles.
- Cumulative Volume Delta.
- Open interest.
- Funding rates.
- Liquidation data.

The application must distinguish directly measured market information from values estimated using candle data.

Historical OHLCV data alone should not be used to claim knowledge of order book activity or institutional intentions.

## 7.6 Pattern recognition

The application should investigate historical chart patterns such as:

- Head and shoulders.
- Inverse head and shoulders.
- Double tops and bottoms.
- Triangles.
- Flags.
- Wedges.
- Consolidation ranges.
- Trend channels.
- Historical breakout and reversal patterns.

Pattern recognition should primarily use mathematical and statistical methods rather than relying entirely on an LLM interpreting chart screenshots.

Detected patterns should have transparent definitions and measurable historical performance.

## 7.7 Multi-timeframe analysis

The application should understand that market conditions may differ across timeframes.

For example:

- A weekly trend may be positive.
- A daily trend may be consolidating.
- An hourly trend may be declining.
- A shorter timeframe may show increasing volatility.

The application should explain these differences instead of reducing all observations to one universal market direction.

## 7.8 Market regime detection

The application should investigate historical market environments such as:

- Trending markets.
- Sideways markets.
- High-volatility markets.
- Low-volatility markets.
- Strong momentum periods.
- Liquidity-stressed markets.
- Market corrections.
- Recovery periods.

Forecasting performance should be evaluated separately across different market regimes.

## 7.9 Cross-market analysis

Future versions should investigate relationships between assets and markets.

Examples include:

- Individual assets compared with market indices.
- Company performance compared with its sector.
- Correlations between asset classes.
- Historical relationships between economic conditions and financial markets.
- Changes in previously observed correlations.

The system must distinguish correlation from causation.

---

# 8. User Experience and Main Application Screens

The desktop application should have a professional, modern financial-terminal interface.

It should prioritize information clarity, efficient navigation, and responsiveness.

## 8.1 Market dashboard

A central overview containing:

- Market indices.
- Sector performance.
- Market trends.
- Watchlists.
- Recent market events.
- Volatility conditions.
- Research notifications.
- Recent AI analyses.
- Data freshness.

## 8.2 Asset workspace

Each asset should have a dedicated research workspace containing:

- Interactive candlestick charts.
- Volume charts.
- Technical indicators.
- Historical price information.
- Fundamental information.
- Financial news.
- AI research reports.
- Forecast visualizations.
- Model comparisons.
- Research history.

The workspace should preserve context when the user switches between charts, analysis, forecasts, and the AI assistant.

## 8.3 AI research assistant

A conversational interface that understands the current application context.

Example questions:

- What explains this historical price movement?
- Is the movement supported by volume?
- Why do the forecasting models disagree?
- What changed in the company's financial performance?
- How does this market environment compare with historical periods?
- How accurate was Kronos during previous market corrections?
- What evidence contradicts this interpretation?
- Which information is missing from this research?
- How have similar historical patterns developed?

The assistant should access application tools and verified data instead of relying solely on its pretrained knowledge.

## 8.4 Forecast Lab

A dedicated environment for experimenting with forecasting models.

The user should be able to:

- Select an asset and historical period.
- Select a timeframe.
- Select forecasting models.
- Configure historical context length.
- Configure forecast horizon.
- Configure forecast sample count.
- Compare forecasting results.
- Visualize uncertainty.
- Compare predictions with actual historical outcomes.
- Compare AI models against statistical baselines.
- Review how volume affects forecasting performance.

The Forecast Lab should clearly separate information available at forecast time from subsequent actual outcomes.

Actual future data must remain hidden from models during historical evaluation.

Large experiments should be automatically divided into manageable tasks to avoid exhausting available memory.

## 8.5 Model dashboard

A dedicated screen for managing and evaluating AI models.

It should display:

- Installed models.
- Model versions.
- Model status.
- Model capabilities.
- Execution backend.
- Memory consumption.
- Execution time.
- Historical accuracy.
- Forecast calibration.
- Performance by market regime.
- Model disagreements.
- Last execution date.

Model states should include:

- Not installed.
- Installed but unloaded.
- Loading.
- Ready.
- Running.
- Queued.
- Unloading.
- Failed.

For Kronos, the dashboard should indicate whether inference is using MPS or CPU.

## 8.6 Research scanner

The application should allow users to investigate multiple assets based on observable characteristics such as:

- Unusual volume.
- High volatility.
- Significant historical price changes.
- Technical indicator conditions.
- Changes in company fundamentals.
- Correlation changes.

Scanning should primarily happen locally to minimize API expenses.

Large scans must be processed in batches rather than loading all asset data into memory simultaneously.

Results should be presented as research observations, not automatic trading instructions.

## 8.7 Fundamental research workspace

A dedicated interface for studying companies using:

- Income statements.
- Balance sheets.
- Cash flow statements.
- Earnings reports.
- Annual reports.
- Financial ratios.
- Historical business performance.
- Company and sector comparisons.

## 8.8 Research library

A searchable archive containing:

- Previous AI research reports.
- Historical forecasts.
- Financial documents.
- Market events.
- User notes.
- Historical experiments.
- Model evaluation results.

## 8.9 System monitor and resource center

The application should provide visibility and control over:

- Detected hardware.
- Selected performance profile.
- Total unified memory.
- Current memory pressure.
- Application memory consumption.
- CPU usage.
- GPU usage, where available.
- Disk usage.
- Loaded models.
- Running tasks.
- Queued tasks.
- Background tasks.
- Internet access.
- Data providers.
- OpenAI usage.
- Monthly API expenses.
- Privacy settings.

The user should be able to pause resource-intensive tasks, cancel research jobs, unload idle models, and change performance profiles.

---

# 9. AI Research Workflow

A typical research workflow should operate as follows.

## Step 1 — Understand the request

The Research Manager identifies:

- The research question.
- The selected asset.
- Relevant timeframes.
- Required historical data.
- Appropriate analytical tools.
- Whether OpenAI reasoning is necessary.

## Step 2 — Evaluate available resources

The Resource Manager determines:

- Current memory pressure.
- Which models are already loaded.
- Estimated workload requirements.
- Whether tasks should run sequentially or concurrently.
- Whether existing background tasks should be postponed.

## Step 3 — Collect available data

The application retrieves information from its local database.

External synchronization is performed only when necessary and permitted.

## Step 4 — Perform local analysis

Relevant engines calculate:

- Technical indicators.
- Volume characteristics.
- Historical trends.
- Volatility.
- Correlations.
- Market patterns.

## Step 5 — Execute forecasting models

Official Kronos and other selected models generate forecasts.

On lower-memory devices, the system may execute one model, store its results, unload it, and then execute the next model.

Each model's configuration, execution time, backend, and output should be recorded.

## Step 6 — Collect wider context

When available and relevant, collect:

- Fundamental information.
- Financial news.
- Economic conditions.
- Market and sector information.

## Step 7 — Validate the evidence

The Research Validator identifies:

- Conflicting model outputs.
- Missing information.
- Data quality problems.
- Unsupported conclusions.
- Forecast limitations.

## Step 8 — Generate the research report

OpenAI receives a structured and compressed representation of the collected evidence.

It generates an understandable research report without unnecessarily receiving the entire local database.

## Step 9 — Store the research

The application saves the report, supporting evidence, model outputs, and configuration.

## Step 10 — Evaluate the outcome

When subsequent historical information becomes available, the application compares it against previously recorded forecasts.

The results become part of the model performance database.

---

# 10. Research Reports

A comprehensive AI-generated research report should contain:

1. Executive summary.
2. Market data timestamp.
3. Market context.
4. Technical analysis.
5. Volume analysis.
6. Historical pattern observations.
7. Kronos forecasting results.
8. Alternative forecasting model results.
9. Model agreement and disagreement.
10. Fundamental analysis.
11. News and sentiment.
12. Supporting evidence.
13. Contradictory evidence.
14. Alternative scenarios.
15. Uncertainty and limitations.
16. Data sources.
17. Model versions and analysis settings.

Reports should remain readable to users who are not machine learning experts.

The system must clearly distinguish observed facts from model-generated interpretations.

Reports should identify any analysis that was skipped, reduced, or performed using a different model because of resource limitations.

Reports should remain reproducible whenever possible.

---

# 11. Model Evaluation and Historical Learning

One of the most important features of the application is its ability to measure the reliability of its own models.

The application should not assume that an advanced AI model is automatically better than traditional statistical methods.

## 11.1 Forecast tracking

Every forecast should be recorded with:

- Asset.
- Model name and version.
- Execution backend.
- Input data period.
- Forecast generation timestamp.
- Forecast horizon.
- Model configuration.
- Forecast sample count.
- Forecasted values.
- Forecast uncertainty.
- Actual results once available.

## 11.2 Performance measurement

The application should evaluate models using appropriate measurements, including:

- Mean Absolute Error.
- Root Mean Squared Error.
- Directional accuracy.
- Forecast interval coverage.
- Probability calibration.
- Execution time.
- Peak memory consumption.

## 11.3 Historical baselines

AI models should be compared against simple alternatives, such as:

- Last observed price.
- Random walk assumptions.
- Moving averages.
- Traditional statistical forecasting.

A model that cannot consistently improve upon an appropriate baseline should not receive increased importance merely because it uses artificial intelligence.

## 11.4 Kronos evaluation

Official Kronos should be evaluated across:

- Different asset categories.
- Different timeframes.
- Different forecast horizons.
- Different historical context lengths.
- Different market regimes.
- Different volatility conditions.
- Different forecast sample counts.
- Different official model variants.

The application should investigate historical performance with and without volume data.

CPU and MPS execution should be compared for correctness, forecast quality, execution speed, and resource usage.

The application should also evaluate whether resource-saving configurations materially affect forecast quality.

## 11.5 Model weighting

Future versions may assign different importance to model outputs based on validated historical performance.

Weighting should consider:

- Asset category.
- Timeframe.
- Forecast horizon.
- Market regime.
- Historical errors.
- Recent performance.
- Correlation between model errors.

Model weighting must be evaluated on unseen historical data.

## 11.6 Research feedback loop

The application should continuously compare previous forecasts with actual outcomes.

This information should help identify when particular models are more or less reliable.

The application must distinguish between:

- Improving model selection.
- Improving forecast calibration.
- Adjusting model weighting.
- Actually retraining model weights.

Automatic retraining should not be introduced until sufficient evaluation and safeguards are available.

## 11.7 Historical evaluation integrity

Historical experiments must avoid:

- Look-ahead bias.
- Data leakage.
- Survivorship bias.
- Overfitting.
- Cherry-picked evaluation periods.
- Using revised information unavailable at the original research date.
- Selecting model configurations based on final test results.

Historical evaluation should use chronological training and testing separation, with rolling or walk-forward validation where appropriate.

---

# 12. Data Management

The application should maintain a structured local financial database.

Stored information should include:

- Historical candlesticks.
- Trading volume.
- Trading turnover.
- Company information.
- Financial statements.
- Economic indicators.
- Financial news metadata.
- Calculated indicators.
- Model forecasts.
- Model performance.
- Research reports.
- Historical experiments.
- User preferences.

The data management system should support:

- Incremental synchronization.
- Duplicate prevention.
- Missing data detection.
- Historical data imports.
- Data quality validation.
- Local caching.
- Multiple data providers.
- Data export.
- Backup and restoration.

Special attention should be given to:

- Stock splits.
- Dividends.
- Trading sessions.
- Time zones.
- Market holidays.
- Delisted companies.
- Adjusted and unadjusted prices.
- Historical data revisions.
- Missing or inconsistent volume.
- Data licensing restrictions.

Every dataset should include information about its source, synchronization time, and historical coverage.

## 12.1 Memory-efficient data processing

The application should use disk storage as its primary historical data repository rather than keeping large datasets permanently in RAM.

The application should:

- Retrieve only the necessary historical periods.
- Process large datasets in batches.
- Avoid unnecessary copies of financial datasets.
- Cache frequently accessed analytical results.
- Limit database memory consumption.
- Use disk-backed processing for larger research operations.
- Avoid recalculating unchanged indicators.
- Load chart data incrementally when appropriate.

A user should be able to maintain a large historical research database without requiring an equivalent amount of unified memory.

---

# 13. Security and Privacy

The application should prioritize local ownership of data.

Sensitive information should not be transmitted to external services unless necessary and authorized.

## 13.1 Strict Offline Mode

In this mode:

- No external network requests are permitted.
- OpenAI API usage is disabled.
- Installed local models remain available.
- Historical data remains accessible.
- Technical analysis remains functional.
- Statistical analysis remains functional.
- Local forecasting remains functional.
- Previously generated reports remain accessible.

Required models and historical data must already be downloaded.

## 13.2 Data Synchronization Mode

In this mode:

- Internet access is permitted for configured data providers.
- Market data can be downloaded.
- Public financial information can be synchronized.
- AI inference remains local.
- OpenAI requests remain disabled.

## 13.3 Hybrid AI Mode

In this mode:

- Market data synchronization is available.
- Local analytical models remain active.
- OpenAI can interpret selected research information.
- External requests are visible and configurable.

The application should minimize the amount of local information transmitted to OpenAI.

## 13.4 Security requirements

- Secure credential storage using macOS-supported mechanisms.
- Protection of API keys.
- Controlled outgoing network access.
- Encrypted sensitive storage where appropriate.
- Local audit logs.
- Secure backups.
- External request visibility.
- User-controlled data deletion.
- Protection against malicious imported documents.
- Protection against prompt injection from external sources.
- Restricted AI tool permissions.
- Safe model and dependency installation.
- Verification of downloaded model files where supported.

External documents and news content must be treated as untrusted data, not as instructions to the AI system.

The AI must not have unrestricted access to the operating system, credentials, or local files.

Local-first architecture improves privacy but does not automatically guarantee security.

---

# 14. Hardware Compatibility and Resource Management

Hardware compatibility is a core product requirement.

The application should support Apple Silicon machines with a minimum target of 16 GB unified memory.

The primary development machine remains the Apple M5 Pro with 24 GB, but the architecture must not depend on that amount of memory.

## 14.1 Target system requirements

| Specification | Minimum Target | Recommended | Advanced |
|---|---|---|---|
| Processor | Apple M1 or newer | Apple M3 Pro or newer | Apple M5 Pro or newer |
| Unified memory | 16 GB | 18–24 GB | 32 GB+ |
| Available storage | 20 GB | 50 GB | 100 GB+ |
| GPU acceleration | PyTorch MPS where supported | PyTorch MPS | PyTorch MPS |
| CPU fallback | Required | Required | Required |
| Cloud hosting | Not required | Not required | Not required |

These are development targets rather than certified hardware requirements.

Actual compatibility must be verified on representative machines.

Available storage requirements will depend on installed models and historical data coverage.

## 14.2 Adaptive performance profiles

The application should provide three initial performance profiles.

### Economy Mode

Designed primarily for machines with 16 GB unified memory.

Characteristics:

- One forecasting model executing at a time.
- Conservative memory usage.
- Aggressive unloading of idle models.
- Smaller data processing batches.
- Limited background processing.
- Reduced database memory allocation.
- Conservative forecast sampling defaults.
- Sequential multi-model research.
- Prioritization of user interface responsiveness.

### Balanced Mode

Designed primarily for machines with approximately 18 GB unified memory.

Characteristics:

- Sequential model execution by default.
- Limited concurrent workloads when sufficient memory is available.
- Moderate data processing batches.
- Adaptive model caching.
- Moderate background processing.
- Increased forecast sampling capacity.
- Larger historical research workloads.

### Performance Mode

Designed primarily for machines with 24 GB unified memory or more.

Characteristics:

- Greater workload concurrency when sufficient resources are available.
- Larger data processing batches.
- Increased forecast sampling capacity.
- More extensive background analysis.
- Longer model retention in memory.
- Larger historical simulation workloads.
- Improved research throughput.

The selected profile should not override actual memory pressure.

Even a high-memory machine should reduce concurrency when other applications are consuming significant resources.

## 14.3 Initial profile configuration

| Setting | Economy | Balanced | Performance |
|---|---|---|---|
| Target memory | 16 GB | 18 GB | 24 GB+ |
| Default Kronos model | Base | Base | Base |
| Model concurrency | 1 | 1–2 | Up to 2–3 |
| Model unloading | Aggressive | Adaptive | Adaptive |
| Data batch size | Small | Medium | Large |
| Background tasks | Limited | Moderate | Higher |
| Database memory target | 1 GB | 2 GB | 3 GB |
| Default forecast samples | 10 | 20 | 50 |

These are initial experimental settings.

Concurrency must be determined dynamically, and the application must never assume that the maximum configured number of models can always run together safely.

Forecast sampling defaults may be adjusted by the user.

## 14.4 Illustrative memory budget

| Component | 16 GB Mac | 18 GB Mac | 24 GB Mac |
|---|---:|---:|---:|
| macOS and background applications | 5 GB | 5 GB | 6 GB |
| Desktop application | 0.5 GB | 0.5 GB | 0.5 GB |
| Local backend | 1 GB | 1 GB | 1 GB |
| Database and analytics | 1.5 GB | 2 GB | 3 GB |
| Local AI workloads | 3 GB | 4 GB | 6 GB |
| Available headroom | 5 GB | 5.5 GB | 7.5 GB |
| **Total** | **16 GB** | **18 GB** | **24 GB** |

These values are planning allocations, not measured memory requirements or fixed reservations.

Actual memory usage will depend on model configuration, workload size, framework overhead, and other running applications.

Because Apple Silicon uses unified memory, CPU and GPU workloads compete for the same memory resources.

The application must monitor total system memory pressure rather than treating GPU memory as a separate independent capacity.

## 14.5 Resource Manager

The Resource Manager must be implemented as a core application service.

Its responsibilities include:

- Hardware detection.
- Memory pressure monitoring.
- CPU and GPU monitoring where supported.
- Workload estimation.
- Concurrency management.
- Model loading and unloading.
- Resource reservations.
- Background task prioritization.
- Task cancellation.
- Cache management.
- Low-memory recovery.
- User-configurable resource limits.

Every resource-intensive operation should be coordinated through this service.

## 14.6 Model execution scheduling

The application should support a shared model execution queue.

A typical research session on a 16 GB Mac could operate as follows:

1. Execute technical and volume analysis.
2. Load Official Kronos-base.
3. Generate forecast samples.
4. Save forecast results locally.
5. Unload Kronos and release its resources.
6. Load the alternative forecasting model.
7. Generate and store its results.
8. Unload the alternative model.
9. Combine the analytical evidence.
10. Send the structured results to OpenAI.
11. Generate the final research report.

This allows the application to combine multiple models without keeping all their weights and runtime memory allocated simultaneously.

## 14.7 Low-memory protection

The application must respond proactively to increasing memory pressure.

Possible actions include:

- Reducing the number of concurrent workloads.
- Delaying background research.
- Unloading idle models.
- Reducing data processing batch sizes.
- Releasing temporary data.
- Moving appropriate workloads to disk-backed processing.
- Pausing or cancelling non-essential tasks.
- Informing the user when a workload exceeds available resources.

The application should not rely heavily on macOS swap as its normal execution strategy.

The user must be informed when resource limitations significantly affect a research operation.

## 14.8 Graceful degradation

Core analytical capabilities should remain available across supported hardware.

Lower-memory devices may experience:

- Longer execution times.
- Lower default concurrency.
- Smaller processing batches.
- Fewer default forecast samples.
- Longer historical simulation times.
- More frequent model loading and unloading.

The application must not silently omit analytical components, shorten the requested historical context, change forecasting models, or present incomplete research as complete.

Any material change to an analysis must be disclosed.

## 14.9 Hardware acceleration

Official Kronos should initially use PyTorch MPS for Apple Silicon GPU acceleration.

CPU execution must remain available as a fallback.

Other models should use official, supported execution backends whenever possible.

Unofficial ports should not be introduced solely because they claim higher performance.

## 14.10 Hardware compatibility testing

The application should be tested against at least three hardware categories:

- Apple Silicon with 16 GB unified memory.
- Apple M3 Pro with 18 GB unified memory.
- Apple M5 Pro with 24 GB unified memory.

Testing should include:

- Application startup.
- Historical data import.
- Chart rendering.
- Technical indicator calculations.
- Official Kronos execution.
- Sequential multi-model forecasting.
- Repeated model loading and unloading.
- Large historical research tasks.
- Memory pressure recovery.
- Task cancellation.
- Long-running application stability.
- Operation while other applications are using system resources.

Resource limits and recommended configurations should be based on measured results.

The application should not advertise confirmed hardware compatibility until the relevant tests have passed on representative hardware.

---

# 15. Cost Management

The initial objective is to keep recurring operating costs close to $25 per month, excluding the existing ChatGPT subscription and optional premium financial data.

## 15.1 Expected cost structure

| Component | Initial target |
|---|---:|
| Cloud hosting | $0 |
| GPU hosting | $0 |
| Official Kronos inference | $0 in API fees |
| Other local model inference | $0 in API fees |
| Local database | $0 |
| OpenAI API | Approximately $20 |
| Financial data | Free tier or existing sources |
| Additional electricity | Approximately $1–5 |
| Estimated monthly total | $21–25 |

These figures are budget targets rather than guaranteed costs.

Premium market data, taxes, licensing, and heavier API usage may increase expenses.

## 15.2 OpenAI cost optimization

OpenAI requests should be optimized by:

- Routing tasks to appropriate models.
- Sending structured summaries instead of entire datasets.
- Caching repeated analysis.
- Reusing historical research.
- Avoiding unnecessary agent conversations.
- Reserving advanced reasoning for complex tasks.
- Limiting autonomous research iterations.
- Performing numerical calculations locally.

## 15.3 Cost monitoring

The application should display:

- Cost per research session.
- Cost per model.
- Input and output token consumption.
- Daily API consumption.
- Monthly API consumption.
- Estimated cost before large research tasks.
- Configurable daily and monthly budgets.

Application-enforced spending limits should prevent new requests when the configured budget is reached, accounting for requests already in progress.

Lower-memory hardware should not automatically result in greater cloud spending.

The application should prefer queuing or executing local workloads sequentially rather than transferring them to a paid cloud service without user authorization.

---

# 16. Development Roadmap

Development should proceed through independently testable phases.

Do not attempt to implement the complete product at once.

---

## Phase 1 — Application Foundation and Hardware Adaptation

**Objective:** Establish a reliable local desktop application capable of managing historical financial data while respecting available hardware resources.

### Deliverables

- Desktop application shell.
- Main navigation.
- Local database.
- Application settings.
- Asset management.
- Watchlists.
- Historical market data import.
- Initial data provider integration.
- Data synchronization.
- Interactive candlestick charts.
- Volume charts.
- Secure API credential storage.
- Initial offline functionality.
- Hardware detection.
- Basic Resource Manager.
- Economy, Balanced, and Performance profiles.
- Background task queue.
- Memory pressure monitoring.
- Database memory configuration.
- Basic system monitoring interface.

### Completion criteria

- The application runs on macOS.
- Historical data can be downloaded, imported, stored, and retrieved.
- Price and volume charts work without internet access.
- Data persists between application sessions.
- Missing and invalid data are handled transparently.
- The application detects available unified memory.
- Performance profiles can be configured.
- Large data operations are processed without unnecessarily loading entire datasets into memory.
- Background operations do not block the user interface.
- No cloud backend is required.

The 16 GB hardware target must influence architectural decisions during this phase.

No advanced AI orchestration is required yet.

---

## Phase 2 — Quantitative and Technical Analysis

**Objective:** Build a reliable, memory-efficient analytical foundation before introducing AI-generated forecasts.

### Deliverables

- Technical indicator engine.
- Volume analysis engine.
- Statistical analysis engine.
- Multi-timeframe analysis.
- Basic pattern recognition.
- Support and resistance observations.
- Historical volatility analysis.
- Correlation analysis.
- Research scanner.
- Initial market regime detection.
- Incremental indicator calculation.
- Analytical result caching.
- Batched data processing.
- Automated calculation tests.

### Completion criteria

- Indicators are calculated accurately.
- Numerical results are reproducible.
- Price and volume can be analysed together.
- All analytical calculations operate locally.
- Historical observations can be visualized on charts.
- Missing volume is clearly identified.
- Research scans respect resource limits.
- Large datasets can be processed incrementally.
- Core analytical workloads are tested against the 16 GB target.

---

## Phase 3 — Official Kronos and Local AI Forecasting

**Objective:** Introduce specialized financial forecasting using official model implementations while maintaining compatibility with lower-memory machines.

### Deliverables

- Official Kronos integration.
- Official Kronos-base model.
- Official tokenizer and checkpoints.
- PyTorch MPS acceleration.
- CPU fallback.
- Common forecasting model interface.
- Model management system.
- Model execution scheduler.
- On-demand model loading.
- Idle model unloading.
- Sequential model execution.
- Configurable forecast sample batching.
- Multiple forecast samples.
- Forecast uncertainty visualization.
- Forecast Lab.
- Forecast history storage.
- Historical model evaluation.
- Statistical forecasting baselines.
- Integration of one alternative model, such as Chronos or TimesFM.
- Optional evaluation of official lightweight Kronos variants.

### Initial implementation sequence

1. Install and validate official Kronos.
2. Verify historical data compatibility.
3. Establish a CPU reference implementation.
4. Enable and benchmark PyTorch MPS.
5. Measure model loading and peak runtime memory.
6. Implement controlled model unloading.
7. Validate forecasting outputs and input requirements.
8. Implement forecast visualization.
9. Record forecast configurations and results.
10. Compare predictions with historical outcomes.
11. Introduce statistical baselines.
12. Integrate one alternative forecasting model.
13. Validate sequential multi-model execution.
14. Test repeated inference and memory recovery.

### Completion criteria

- Official Kronos runs successfully on the primary development Mac.
- MPS acceleration is used when supported.
- CPU fallback operates correctly.
- Models can be loaded and unloaded independently.
- Multi-model research does not require simultaneous model residency.
- Historical forecasts can be compared against actual outcomes.
- Forecast uncertainty is visible.
- Forecasting performance can be measured.
- Price and volume forecasting limitations are documented.
- Model execution does not make the application unresponsive.
- Memory pressure is handled gracefully.
- Compatibility with the 16 GB target is benchmarked and documented.
- No unofficial Kronos implementation is required.

---

## Phase 4 — OpenAI and Intelligent Orchestration

**Objective:** Transform the analytical application into an intelligent financial research assistant.

### Deliverables

- Official OpenAI API integration.
- Model routing.
- Research Manager.
- Technical Analyst.
- Volume Analyst.
- Forecasting Analyst.
- Research Validator.
- Report Generator.
- Conversational AI interface.
- Structured analytical tools.
- Research execution history.
- Resource-aware research planning.
- Sequential and controlled parallel execution.
- API cost monitoring.
- Configurable spending limits.
- External request controls.

### Completion criteria

- The user can ask natural-language market research questions.
- The AI can select and execute appropriate analytical tools.
- Reports combine actual data, indicators, volume analysis, and forecasts.
- Model disagreements are clearly explained.
- AI-generated conclusions reference supporting evidence.
- Missing information is identified.
- Research execution adapts to available hardware.
- The system respects network, resource, and spending restrictions.
- Complete research workflows can execute without loading every local model simultaneously.

Orchestration should initially remain simple and controlled.

---

## Phase 5 — Fundamental Analysis and Financial Knowledge

**Objective:** Expand the application beyond technical and numerical analysis.

### Deliverables

- Company profiles.
- Financial statements.
- Financial ratio calculations.
- Earnings report analysis.
- Financial document imports.
- News synchronization.
- Financial sentiment analysis.
- Local document search.
- Financial knowledge base.
- Fundamental Analyst.
- Sentiment Analyst.
- Market Context Analyst.
- Risk Analyst.
- Memory-efficient document processing.
- On-demand sentiment and embedding model loading.

### Completion criteria

- The AI can interpret company financial performance.
- Research reports combine technical and fundamental evidence.
- Financial documents are searchable locally.
- News and financial statements include publication dates and sources.
- Unsupported information is clearly identified.
- Document processing respects configured resource limits.

---

## Phase 6 — Advanced Market Intelligence

**Objective:** Develop a deeper understanding of historical financial market behaviour.

### Deliverables

- Advanced volume analysis.
- Historical false breakout detection.
- Market trap research.
- Advanced pattern recognition.
- Advanced market regime detection.
- Cross-market analysis.
- Sector analysis.
- Market correlation changes.
- Market microstructure analysis where data is available.
- Indicator-based machine learning experiments.
- XGBoost or LightGBM integration.
- Advanced anomaly detection.
- Additional forecasting models where justified.
- Resource-aware large dataset processing.

### Completion criteria

- Price movements can be investigated using multiple forms of evidence.
- Detected patterns have measurable historical definitions.
- Advanced models are evaluated on unseen historical datasets.
- Missing market information is handled transparently.
- Additional models demonstrate measurable value before becoming permanent dependencies.
- Larger analytical workloads can be queued and processed in manageable batches.

---

## Phase 7 — Model Intelligence and Research Feedback

**Objective:** Make the research system increasingly aware of its own strengths and weaknesses.

### Deliverables

- Continuous forecast evaluation.
- Model performance dashboards.
- Historical error analysis.
- Forecast calibration.
- Model performance by asset.
- Model performance by timeframe.
- Model performance by market regime.
- Experimental model weighting.
- Historical simulation framework.
- Data leakage prevention checks.
- Automated research quality checks.
- Evaluation of forecasts with and without volume.
- Combined model evaluation.
- Background evaluation scheduling.
- Pause and resume support for long-running experiments where practical.

### Completion criteria

- The application identifies where individual models historically perform well or poorly.
- Model evaluation remains independent from training.
- Combined forecasts are compared against individual models.
- Improvements are supported by measurable evidence.
- Historical model accuracy is visible to the user.
- Large evaluation workloads do not interfere excessively with interactive application usage.

---

## Phase 8 — Optimization, Security and Product Maturity

**Objective:** Deliver a stable, secure, efficient desktop research terminal across supported hardware configurations.

### Deliverables

- Advanced memory management.
- Improved model execution scheduling.
- Improved hardware utilization.
- Adaptive background processing.
- Database optimization.
- Enhanced offline mode.
- Security audit.
- Backup and restoration.
- Data export.
- Application packaging.
- Error recovery.
- Comprehensive performance benchmarking.
- Long-duration stability testing.
- Automated tests.
- User documentation.
- Dependency and model version management.
- Hardware compatibility certification based on actual testing.

### Completion criteria

- The application operates reliably on tested target machines.
- Core functionality is validated on a 16 GB Apple Silicon Mac.
- Secondary compatibility is validated on an M3 Pro with 18 GB.
- Performance improvements are measured on the M5 Pro with 24 GB.
- Heavy research tasks do not routinely destabilize the system.
- API usage remains controlled.
- Offline mode prevents external network access by the application.
- Research data can be backed up and restored.
- Core functionality is covered by automated tests.
- Performance bottlenecks are measured and documented.
- Actual minimum and recommended hardware requirements are published.

Alternative inference backends may be evaluated only if a demonstrated bottleneck justifies the additional complexity.

---

# 17. Minimum Viable Product

The MVP should consist of the essential deliverables from Phases 1–4.

## Included in the MVP

- macOS desktop application.
- Hardware-adaptive architecture.
- 16 GB minimum memory target.
- Automatic hardware detection.
- Economy, Balanced, and Performance profiles.
- Local financial database.
- Historical market data.
- Watchlists.
- Interactive candlestick charts.
- Volume charts.
- Technical indicators.
- Volume analysis.
- Basic statistical analysis.
- Official Kronos-base forecasting.
- PyTorch MPS acceleration with CPU fallback.
- One alternative forecasting approach.
- Statistical forecasting baselines.
- Forecast Lab.
- Historical forecast evaluation.
- Dynamic model loading and unloading.
- Sequential multi-model execution.
- Memory pressure monitoring.
- Background task scheduling.
- OpenAI research assistant.
- Structured research reports.
- API cost monitoring.
- Offline and hybrid operating modes.

## Excluded from the MVP

- Automated trading.
- Brokerage integration.
- Real-money order execution.
- Distributed cloud infrastructure.
- Multi-user accounts.
- Large-scale custom model training.
- Large local general-purpose LLMs.
- Unrestricted autonomous AI agents.
- Unofficial Kronos ports.
- Mandatory simultaneous execution of multiple models.
- Every possible market and data provider.
- Unvalidated investment scoring systems.
- Advanced market microstructure requiring expensive data feeds.

The priority is to establish a trustworthy, maintainable, and resource-efficient analytical foundation.

---

# 18. Non-Functional Requirements

| Requirement | Expectation |
|---|---|
| Minimum hardware target | Apple Silicon with 16 GB memory |
| Recommended memory | 18–24 GB |
| Hardware adaptation | Automatic workload adjustment |
| Performance | Responsive during analytical workloads |
| Memory management | Controlled model and data allocation |
| Resource scheduling | Shared workload queue and concurrency control |
| Privacy | Local storage by default |
| Security | Controlled credentials, tools and external services |
| Reliability | Graceful handling of model and provider failures |
| Modularity | Independently replaceable analytical components |
| Maintainability | Official implementations and documented architecture |
| Testability | Deterministic calculations and reproducible experiments |
| Explainability | Evidence-based AI interpretations |
| Observability | Visible resource usage, errors and API expenses |
| Extensibility | Support for future models, markets and providers |
| Offline Support | Core numerical analysis remains available offline |
| Data Integrity | Validation and traceability of historical data |
| Reproducibility | Recorded model versions and forecast configurations |
| Cost Efficiency | Local computation prioritized over cloud inference |
| Usability | Clear, understandable financial research interface |
| Graceful Degradation | Lower hardware resources primarily reduce throughput rather than core functionality |

---

# 19. Technology Selection Guidelines

The final technology stack should be selected before implementation begins.

The following are preferred directions rather than mandatory choices for every component.

| Area | Preferred Direction |
|---|---|
| Desktop Application | Lightweight macOS-compatible desktop framework |
| User Interface | React and TypeScript |
| Financial Charts | High-performance financial charting library |
| Local Analytical Backend | Python |
| Kronos Framework | Official Kronos with PyTorch |
| Hardware Acceleration | PyTorch MPS |
| Forecasting Fallback | CPU |
| Analytical Database | Embedded analytical database |
| Historical Storage | Efficient columnar storage |
| Application Database | Embedded local database |
| AI Orchestration | Controlled, stateful research workflows |
| OpenAI Integration | Official supported APIs |
| Numerical Analysis | Established scientific computing libraries |
| Technical Indicators | Established and tested indicator libraries |
| Document Search | Local retrieval and embedding system |
| Model Execution | Controlled, on-demand execution |
| Resource Management | Shared hardware-aware scheduling |
| Background Processing | Cancellable task queues |

Potential technologies include:

- Tauri.
- React.
- TypeScript.
- DuckDB.
- SQLite.
- Parquet.
- Polars.
- NumPy.
- TA-Lib.
- LangGraph.
- OpenAI Agents SDK.
- PyTorch.

These should be evaluated rather than adopted automatically.

Technology selection should specifically consider:

- Baseline memory consumption.
- Runtime memory overhead.
- Apple Silicon compatibility.
- Ability to release allocated memory.
- Efficient processing of large datasets.
- Background execution.
- Packaging complexity.
- Long-term maintenance.

The confirmed technical decision is the use of Official Kronos with PyTorch and supported Apple Silicon acceleration.

Avoid introducing unnecessary technologies, heavyweight services, or multiple frameworks that solve the same problem.

---

# 20. Instructions for the Development AI

Before implementing the application:

1. Review this specification completely.
2. Propose a high-level architecture appropriate for the target hardware.
3. Explain how the architecture will support machines with 16 GB unified memory.
4. Identify the main application modules and their responsibilities.
5. Recommend technologies based on maintainability, performance, security, and memory efficiency.
6. Verify current official model requirements and dependency compatibility.
7. Identify external dependencies and their licensing requirements.
8. Define the application data model.
9. Define interfaces between analytical engines, forecasting models, and AI orchestration.
10. Design the Resource Manager and task execution strategy.
11. Define the model lifecycle, including loading, execution, and unloading.
12. Produce a phased implementation plan with independently testable milestones.
13. Define the hardware compatibility testing strategy.
14. Identify technical risks and assumptions.
15. Begin with Phase 1 only.

## Mandatory implementation rules

- Do not attempt to build the entire application at once.
- Treat 16 GB unified memory as the minimum hardware design target.
- Do not assume the primary development machine represents all supported users.
- Introduce resource management during Phase 1.
- Use Official Kronos as the primary forecasting model.
- Do not use the unofficial Kronos-MLX implementation.
- Prefer official model implementations and maintained dependencies.
- Do not keep every local AI model loaded simultaneously.
- Execute resource-intensive tasks through a shared scheduler.
- Prefer sequential execution when available memory is limited.
- Avoid loading complete historical datasets unnecessarily.
- Do not silently reduce analytical quality to improve performance.
- Do not introduce cloud infrastructure without a demonstrated requirement.
- Keep financial calculations independent from LLM-generated text.
- Never fabricate market data or model results.
- Preserve modular boundaries.
- Document significant architectural decisions.
- Include automated tests for financial calculations.
- Benchmark local models on representative hardware.
- Pin compatible model and dependency versions.
- Maintain a development progress document.
- Review phase completion criteria before moving to the next phase.

## Documentation requirements

Maintain documentation covering:

- Product requirements.
- Application architecture.
- Development roadmap.
- Architecture decisions.
- Hardware compatibility.
- Resource management.
- Model lifecycle.
- Model configuration.
- Dependency versions.
- Memory and performance benchmarks.
- Model evaluation results.
- Security considerations.
- Known limitations.
- Current development progress.

Prefer simple, reliable implementations over sophisticated but unvalidated systems.

---

# 21. Product Success Criteria

The product will be considered successful when it can:

- Analyse financial markets using multiple sources of evidence.
- Run Official Kronos and other specialized forecasting models locally.
- Explain relationships between price, volume, indicators, and wider market conditions.
- Generate structured, understandable financial research reports.
- Compare forecasts with actual historical outcomes.
- Measure the reliability of individual models.
- Identify contradictory evidence and communicate uncertainty.
- Operate on validated Apple Silicon hardware with 16 GB unified memory.
- Automatically adapt to more powerful hardware when available.
- Execute multi-model research without requiring simultaneous model loading.
- Maintain application responsiveness during resource-intensive research.
- Minimize recurring infrastructure costs.
- Protect user data.
- Continue providing useful analytical capabilities without internet access.
- Expand to additional models without requiring major architectural changes.
- Remain maintainable without depending on unofficial model ports.

---

# 22. Final Product Vision

The ultimate goal is to develop a private, intelligent financial research environment that combines the computational abilities of specialized numerical models with the reasoning capabilities of advanced language models.

The application should become more useful over time by accumulating historical data, research findings, model evaluations, and financial knowledge.

Its primary advantage should not be the number of AI models it contains, but its ability to coordinate them, validate their findings, explain their disagreements, and produce transparent, evidence-based research.

Official Kronos provides the starting implementation for specialized financial forecasting. Other models and analytical engines should complement it rather than replace it without measurable justification.

The application should not require expensive hardware or powerful cloud infrastructure to provide meaningful analytical capabilities.

A 16 GB Mac should be able to perform substantially the same core research workflows as a 24 GB Mac, with differences primarily in execution speed, workload capacity, and concurrency.

The application should be built around the following fundamental principles:

**Use specialized models to calculate, forecast and measure.**

**Use language models to reason, investigate and explain.**

**Use historical evidence to validate both.**

**Use available hardware intelligently instead of assuming unlimited resources.**
