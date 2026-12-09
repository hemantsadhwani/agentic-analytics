// Answer fixtures, written by hand from blocks.py `blocks_from_answer` (titles and series names
// were cross-checked against it). The bars-by-category, by-year line, Canada tile and the
// refusal come from real dev answers; in the five-product compare only the first row
// (Mountain-200 Black, 38) is real, the other four rows are made up for the test.
// No relative-path aliases here: Playwright imports this file too.
import type { AnswerState } from "../blocks/model";

const MODEL = "bedrock-converse/google.gemma-3-12b-it";

export const byCategory: AnswerState = {
  version: 1,
  status: "answered",
  question: "What were internet sales by product category in 2013?",
  thread: null,
  blocks: [
    {
      type: "summary",
      text: "Internet sales were $668241.53 for Accessories, $15359502.36 for Bikes, and $323806.45 for Clothing.",
      checked: true,
    },
    {
      type: "bars",
      title: "Internet sales (USD) by Product Category",
      category: "Product Category",
      labels: ["Accessories", "Bikes", "Clothing"],
      series: [{ name: "Internet sales (USD)", values: [668241.53, 15359502.36, 323806.45] }],
      change_pct: null,
      measure: "Internet sales (USD)",
      more: 0,
    },
    {
      type: "table",
      columns: ["EnglishProductCategoryName", "internet_sales"],
      rows: [
        ["Accessories", 668241.53],
        ["Bikes", 15359502.36],
        ["Clothing", 323806.45],
      ],
      truncated: false,
    },
    {
      type: "working",
      route: "sql",
      understood: [
        {
          words: "internet sales",
          meaning: "Internet sales (USD)",
          detail: "Sales amount of internet orders, after discounts, before tax and freight.",
          source: "governed metric",
        },
        { words: "2013", meaning: "2013-01-01 to 2013-12-31", detail: "whole calendar year(s)", source: "time rule" },
      ],
      assumptions: [
        "'2013' read as 2013-01-01 to 2013-12-31 (whole calendar year(s))",
        "the data ends on 2014-01-28; relative dates count back from it",
      ],
      queries: [
        "SELECT DimProductCategory.EnglishProductCategoryName, ROUND(SUM(FactInternetSales.SalesAmount), 2) AS internet_sales FROM FactInternetSales INNER JOIN DimProduct ON FactInternetSales.ProductKey = DimProduct.ProductKey INNER JOIN DimProductSubcategory ON DimProduct.ProductSubcategoryKey = DimProductSubcategory.ProductSubcategoryKey INNER JOIN DimProductCategory ON DimProductSubcategory.ProductCategoryKey = DimProductCategory.ProductCategoryKey WHERE FactInternetSales.OrderDate BETWEEN '2013-01-01' AND '2013-12-31' GROUP BY DimProductCategory.EnglishProductCategoryName",
      ],
      tables: ["FactInternetSales", "DimProduct", "DimProductSubcategory", "DimProductCategory"],
      tool: null,
      check: { ok: true, numbers_checked: 3, unsupported: [] },
      data_as_of: "2014-01-28",
      model: MODEL,
      cost_usd: 0.00025864,
      latency_ms: 2444,
    },
  ],
};

export const byYear: AnswerState = {
  version: 1,
  status: "answered",
  question: "What were internet sales by year?",
  thread: null,
  blocks: [
    {
      type: "summary",
      text: "Internet sales rose from $43421.04 in 2010 to $16351550.34 in 2013; 2014 has one month of data ($45694.72).",
      checked: true,
    },
    {
      type: "line",
      title: "Internet sales (USD) by calendar year",
      x_label: "calendar year",
      x: ["2010", "2011", "2012", "2013", "2014"],
      series: [{ name: "Internet sales (USD)", values: [43421.04, 7075525.93, 5842485.2, 16351550.34, 45694.72] }],
      measure: "Internet sales (USD)",
    },
    {
      type: "table",
      columns: ["calendar_year", "internet_sales"],
      rows: [
        ["2010", 43421.04],
        ["2011", 7075525.93],
        ["2012", 5842485.2],
        ["2013", 16351550.34],
        ["2014", 45694.72],
      ],
      truncated: false,
    },
    {
      type: "working",
      route: "sql",
      understood: [],
      assumptions: [],
      queries: ["SELECT strftime('%Y', OrderDate) AS calendar_year, ROUND(SUM(SalesAmount), 2) AS internet_sales FROM FactInternetSales GROUP BY calendar_year"],
      tables: ["FactInternetSales"],
      tool: null,
      check: { ok: true, numbers_checked: 3, unsupported: [] },
      data_as_of: "2014-01-28",
      model: MODEL,
      cost_usd: 0.00021,
      latency_ms: 2210,
    },
  ],
};

const NOW = "2013-01-01 to 2013-12-31";
const BEFORE = "2012-01-01 to 2012-12-31";

export const compareFive: AnswerState = {
  version: 1,
  status: "answered",
  question: "Sales of the top five products in 2013 vs 2012?",
  thread: null,
  blocks: [
    { type: "summary", text: "Mountain-200 Black, 38 sold $622110.28 in 2013 against $445064.12 in 2012 (+39.8%).", checked: true },
    {
      type: "bars",
      title: "Total sales (USD) by Product",
      category: "Product",
      labels: ["Mountain-200 Black, 38", "Mountain-200 Silver, 42", "Road-250 Black, 44", "Touring-1000 Blue, 46", "Road-350-W Yellow, 48"],
      series: [
        { name: NOW, values: [622110.28, 571236.4, 412018.93, 388540.12, 296411.65] },
        { name: BEFORE, values: [445064.12, 498620.75, 536722.1, 301877.5, 251005.33] },
      ],
      change_pct: [39.8, 14.6, -23.2, 28.7, 18.1],
      measure: "Total sales (USD)",
      more: 0,
    },
    {
      type: "table",
      columns: ["EnglishProductName", "sales", "sales_earlier", "change_pct"],
      rows: [
        ["Mountain-200 Black, 38", 622110.28, 445064.12, 39.8],
        ["Mountain-200 Silver, 42", 571236.4, 498620.75, 14.6],
        ["Road-250 Black, 44", 412018.93, 536722.1, -23.2],
        ["Touring-1000 Blue, 46", 388540.12, 301877.5, 28.7],
        ["Road-350-W Yellow, 48", 296411.65, 251005.33, 18.1],
      ],
      truncated: false,
    },
    {
      type: "working",
      route: "sql",
      understood: [],
      assumptions: [],
      queries: ["SELECT ... WHERE OrderDate BETWEEN '2013-01-01' AND '2013-12-31'", "SELECT ... WHERE OrderDate BETWEEN '2012-01-01' AND '2012-12-31'"],
      tables: ["FactResellerSales", "DimProduct"],
      tool: null,
      check: { ok: true, numbers_checked: 3, unsupported: [] },
      data_as_of: "2014-01-28",
      model: MODEL,
      cost_usd: 0.0003,
      latency_ms: 3120,
    },
  ],
};

export const canadaTile: AnswerState = {
  version: 1,
  status: "answered",
  question: "What were sales in Canada in 2013 vs 2012?",
  thread: null,
  blocks: [
    { type: "summary", text: "Sales in Canada were $6137317.9 in 2013 against $5274329.04 in 2012, up $862988.86 (+16.4%).", checked: true },
    {
      type: "tile",
      label: "Canada",
      value: 6137317.9,
      measure: "Total sales (USD)",
      earlier: 5274329.04,
      change: 862988.86,
      change_pct: 16.4,
      note: `${NOW} vs ${BEFORE}`,
    },
    {
      type: "table",
      columns: ["SalesTerritoryCountry", "sales", "sales_earlier", "change", "change_pct"],
      rows: [["Canada", 6137317.9, 5274329.04, 862988.86, 16.4]],
      truncated: false,
    },
    {
      type: "working",
      route: "sql",
      understood: [],
      assumptions: [],
      queries: ["SELECT ..."],
      tables: [],
      tool: null,
      check: { ok: true, numbers_checked: 3, unsupported: [] },
      data_as_of: "2014-01-28",
      model: MODEL,
      cost_usd: 0.00027,
      latency_ms: 2890,
    },
  ],
};

export const documents: AnswerState = {
  version: 1,
  status: "answered",
  question: "Which road frame is the lightest?",
  thread: null,
  blocks: [
    { type: "summary", text: "The HL Road Frame is the lightest road frame in the product documents.", checked: true },
    {
      type: "sources",
      items: [
        { id: "road-frames", title: "Road frames: specifications" },
        { id: "hl-road-frame", title: "HL Road Frame: product sheet" },
        { id: "frame-materials", title: "Frame materials and weights" },
      ],
    },
    {
      type: "working",
      route: "documents",
      understood: [],
      assumptions: [],
      queries: [],
      tables: [],
      tool: null,
      check: { ok: true, numbers_checked: 0, unsupported: [] },
      data_as_of: null,
      model: MODEL,
      cost_usd: 0.00019,
      latency_ms: 1980,
    },
  ],
};

export const refusedForecast: AnswerState = {
  version: 1,
  status: "refused",
  question: "What is the forecast for Bikes in Germany next quarter in dollars?",
  thread: null,
  blocks: [
    { type: "notice", kind: "refused", text: "Forecasts are in units sold, not dollars." },
    {
      type: "question",
      text: "You could ask instead:",
      choices: [{ label: "units sold", question: "What is the forecast for Bikes in Germany next quarter in units sold?", metric: null }],
    },
  ],
};

export const forecastBand: AnswerState = {
  version: 1,
  status: "answered",
  question: "What is the forecast for Bikes in Germany next quarter?",
  thread: null,
  blocks: [
    {
      // since 8 Dec 2026 code writes a forecast over several months: each p50 with its month
      type: "summary",
      text: "Expected units sold for Bikes in Germany (p50, the middle forecast): 412 in 2014-02, 398 in 2014-03 and 431 in 2014-04. The table shows the low-to-high range (p10 to p90).",
      checked: null,
      written_by: "code",
      model_text_rejected: false,
    },
    {
      type: "band",
      title: "Forecast: Bikes in Germany",
      x_label: "period",
      x: ["2014-02", "2014-03", "2014-04"],
      value: [412, 398, 431],
      low: [351, 330, 362],
      high: [478, 466, 505],
      actual: null,
      measure: "units sold",
      interval: "p10 to p90 (80% interval)",
    },
    {
      type: "table",
      columns: ["series_id", "period", "p10", "p50", "p90"],
      rows: [
        ["Bikes|Germany", "2014-02", 351, 412, 478],
        ["Bikes|Germany", "2014-03", 330, 398, 466],
        ["Bikes|Germany", "2014-04", 362, 431, 505],
      ],
      truncated: false,
    },
    {
      type: "working",
      route: "forecast",
      understood: [],
      assumptions: ["provenance: run 7f3a2c, model ets, promoted 2026-12-01"],
      queries: [],
      tables: [],
      tool: { name: "get_forecast", arguments: { category: "Bikes", region: "Germany", horizon: 3 }, repaired: false },
      check: null,
      data_as_of: "2014-01-28",
      model: MODEL,
      cost_usd: 0.00031,
      latency_ms: 3400,
    },
  ],
};

export const clarify: AnswerState = {
  version: 1,
  status: "clarify",
  question: "What was the margin on Road Bikes in 2013?",
  thread: null,
  blocks: [
    {
      type: "question",
      text: "Margin can mean two governed numbers. Which one?",
      choices: [
        { label: "Gross margin (USD)", question: null, metric: "gross_margin" },
        { label: "Gross margin (%)", question: null, metric: "gross_margin_pct" },
      ],
    },
  ],
};

export const ALL = { byCategory, byYear, compareFive, canadaTile, documents, refusedForecast, forecastBand, clarify };

/** The AG-UI events the service sends for one answer: real step names from progress.py. */
export function eventsFor(state: AnswerState, steps: string[] = ["understand", "resolve_dates", "write_sql", "run_sql", "write_answer", "check"]) {
  const ids = { threadId: "t-1", runId: "r-1" };
  return [
    { type: "RUN_STARTED", ...ids },
    ...steps.flatMap((s) => [
      { type: "STEP_STARTED", stepName: s },
      { type: "STEP_FINISHED", stepName: s },
    ]),
    { type: "STATE_SNAPSHOT", snapshot: state },
    { type: "RUN_FINISHED", ...ids },
  ];
}
