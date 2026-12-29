# The sales tables: names, columns and places

Made from `specs/sales_tables.yaml` by `python -m sales_pipeline contract --write`. Do not edit by hand.
The decision is [ADR-0047](../adr/0047-sales-data-pipeline.md).
On dev since 28 Dec 2026, live on prod since 29 Dec 2026.

**In one line:** this is what releases 4 (Aurora DSQL) and 6 (AWS Context) may rely on.

## Databases in the Glue catalogue

| Layer | dev | prod |
|---|---|---|
| gold, the agreed tables | `aref_dev_sales_gold` | `aref_prod_sales_gold` |
| silver, clean rows and quarantine | `aref_dev_sales_silver` | `aref_prod_sales_silver` |
| ops, run and file records | `aref_dev_sales_ops` | `aref_prod_sales_ops` |

Athena workgroup: `aref-dev-sales` and `aref-prod-sales`. One query may read at most 100 MB.

## Places in S3

One private bucket for each environment: `aref-<env>-sales-<account>`.

| Key | What it holds | Format |
|---|---|---|
| `incoming/<source>/.../<Table>.csv` | Where an approved sender puts a file | as sent |
| `raw/<source>/<Table>/<sha256>/<Table>.csv` | The exact copy, never edited | as sent |
| `silver/<version>/<table>/data.parquet` | Clean rows, quarantine, repeats | Parquet, snappy |
| `gold/<version>/<table>/data.parquet` | The agreed tables | Parquet, snappy |
| `gold/live.json` | The one pointer: `{"version": ...}`. It names the live version | JSON |
| `live/<layer>/<table>/data.parquet` | The live version again, for the Glue tables | Parquet, snappy |
| `ops/raw_files/`, `ops/run_balance/` | One JSON line for each file, one for each run | JSON lines |
| `ops/decisions/` | What a person decided about a file or a version, when, and every decision before | JSON |
| `ops/versions/` | What each version was made from: files, decisions, rules | JSON |
| `ops/arrivals/`, `ops/refused_files/` | Full-table files already taken in; files the door refused | JSON |
| `athena-results/` | Query results, deleted after 7 days | CSV |

- **No partitions.** The largest table is about 3 MB; many small files would make it slower.
- **A version** is a short code made from the raw files, the decisions and the rules.
  Same input, same version.
- **To read all tables of one version:** read `gold/live.json` first, then only that version's folder.
- **`live/` is copied after the switch**, one table after the other. A query that joins two tables in
  those seconds can see two versions, or fail once and work on the next try. A loader uses the pointer.

## For release 4: the same answers as today's database

Today's database stores money as floating-point numbers and dates as text. These tables do not.

- **Money.** A view that must give today's answers casts it: `CAST(sales_amount AS double precision)`.
  The golden questions were compared that way, in SQLite: gold's money went into floating-point columns.
- **Without the cast** the sums are exact, and a rounded total can differ by one cent from today's. It
  happens when the true sum ends in exactly half a cent: 33 sales and 30 margin values of `monthly_sales`.
- **Dates.** Today they are text, `YYYY-MM-DD`. A view gives `to_char(order_date, 'YYYY-MM-DD')`.
- **An empty part of a key.** `subcategory_key` belongs to the key of `monthly_sales` and can be empty,
  because a product may have no subcategory. A primary key does not allow that: use a unique index, or a
  value such as 0 for "none".

## Gold tables

`raw_file` and `raw_row` are in every table except `monthly_sales`.

### `dim_date`

One row for each calendar day. Key: `date_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `date_key` | `bigint` | `DateKey` | The day as yyyymmdd; joins to fact_sales.order_date_key |
| `calendar_date` | `date` | `FullDateAlternateKey` |  |
| `day_name` | `string` | `EnglishDayNameOfWeek` |  |
| `day_of_month` | `bigint` | `DayNumberOfMonth` |  |
| `month_name` | `string` | `EnglishMonthName` |  |
| `month_number` | `bigint` | `MonthNumberOfYear` |  |
| `calendar_quarter` | `bigint` | `CalendarQuarter` |  |
| `calendar_year` | `bigint` | `CalendarYear` |  |
| `fiscal_quarter` | `bigint` | `FiscalQuarter` |  |
| `fiscal_year` | `bigint` | `FiscalYear` |  |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `dim_territory`

Sales territories, their country and their group of countries. A market is a territory in one channel. Key: `territory_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `territory_key` | `bigint` | `SalesTerritoryKey` |  |
| `territory_name` | `string` | `SalesTerritoryRegion` | Such as Northwest or France |
| `country` | `string` | `SalesTerritoryCountry` |  |
| `territory_group` | `string` | `SalesTerritoryGroup` | North America, Europe or Pacific |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `dim_geography`

Cities of customers and stores. Key: `geography_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `geography_key` | `bigint` | `GeographyKey` |  |
| `city` | `string` | `City` |  |
| `state_province` | `string` | `StateProvinceName` |  |
| `country` | `string` | `EnglishCountryRegionName` |  |
| `postal_code` | `string` | `PostalCode` |  |
| `territory_key` | `bigint` | `SalesTerritoryKey` |  |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `dim_category`

Product categories: Bikes, Components, Clothing, Accessories. Key: `category_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `category_key` | `bigint` | `ProductCategoryKey` |  |
| `category_name` | `string` | `EnglishProductCategoryName` |  |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `dim_subcategory`

Product subcategories, such as Helmets or Mountain Bikes. Key: `subcategory_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `subcategory_key` | `bigint` | `ProductSubcategoryKey` |  |
| `subcategory_name` | `string` | `EnglishProductSubcategoryName` |  |
| `category_key` | `bigint` | `ProductCategoryKey` |  |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `dim_product`

Products. One product code can have several product_key rows, one for each price period. Key: `product_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `product_key` | `bigint` | `ProductKey` | The one id of a product row; joins to fact_sales |
| `product_code` | `string` | `ProductAlternateKey` | The business code, such as HL-U509-R |
| `subcategory_key` | `bigint` | `ProductSubcategoryKey` | can be empty |
| `product_name` | `string` | `EnglishProductName` |  |
| `color` | `string` | `Color` |  |
| `standard_cost` | `decimal(19,4)` | `StandardCost` | USD; can be empty |
| `list_price` | `decimal(19,4)` | `ListPrice` | USD; can be empty |
| `dealer_price` | `decimal(19,4)` | `DealerPrice` | USD; can be empty |
| `size` | `string` | `Size` | can be empty |
| `product_line` | `string` | `ProductLine` | can be empty |
| `class` | `string` | `Class` | can be empty |
| `style` | `string` | `Style` | can be empty |
| `model_name` | `string` | `ModelName` | can be empty |
| `description` | `string` | `EnglishDescription` | can be empty |
| `status` | `string` | `Status` | Current, or empty for an old price period; can be empty |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `dim_customer`

Internet customers, without names, e-mails, phones, addresses or birth dates. Those columns stay in raw. Key: `customer_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `customer_key` | `bigint` | `CustomerKey` |  |
| `geography_key` | `bigint` | `GeographyKey` |  |
| `marital_status` | `string` | `MaritalStatus` |  |
| `gender` | `string` | `Gender` |  |
| `yearly_income` | `decimal(19,4)` | `YearlyIncome` | USD |
| `total_children` | `bigint` | `TotalChildren` |  |
| `education` | `string` | `EnglishEducation` |  |
| `occupation` | `string` | `EnglishOccupation` |  |
| `house_owner_flag` | `bigint` | `HouseOwnerFlag` | 1 = owns a house |
| `cars_owned` | `bigint` | `NumberCarsOwned` |  |
| `first_purchase_date` | `date` | `DateFirstPurchase` |  |
| `commute_distance` | `string` | `CommuteDistance` |  |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `dim_store`

Reseller shops that buy bikes to sell them on. Key: `store_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `store_key` | `bigint` | `ResellerKey` | The one id of a store; joins to fact_sales |
| `geography_key` | `bigint` | `GeographyKey` |  |
| `business_type` | `string` | `BusinessType` |  |
| `store_name` | `string` | `ResellerName` |  |
| `number_employees` | `bigint` | `NumberEmployees` |  |
| `product_line` | `string` | `ProductLine` |  |
| `annual_sales` | `decimal(19,4)` | `AnnualSales` | The shop's own yearly sales in USD, not ours to it |
| `year_opened` | `bigint` | `YearOpened` |  |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `dim_promotion`

Discount campaigns. Row 1 is "No Discount". Key: `promotion_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `promotion_key` | `bigint` | `PromotionKey` |  |
| `promotion_name` | `string` | `EnglishPromotionName` |  |
| `discount_pct` | `decimal(9,4)` | `DiscountPct` | 0.02 means 2 percent |
| `promotion_type` | `string` | `EnglishPromotionType` |  |
| `promotion_category` | `string` | `EnglishPromotionCategory` |  |
| `start_date` | `date` | `StartDate` |  |
| `end_date` | `date` | `EndDate` |  |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `dim_currency`

Currencies of orders. The money columns are not converted. Key: `currency_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `currency_key` | `bigint` | `CurrencyKey` |  |
| `currency_code` | `string` | `CurrencyAlternateKey` |  |
| `currency_name` | `string` | `CurrencyName` |  |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `dim_sales_reason`

Reasons an internet customer can give for buying. Key: `sales_reason_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `sales_reason_key` | `bigint` | `SalesReasonKey` |  |
| `sales_reason_name` | `string` | `SalesReasonName` |  |
| `sales_reason_type` | `string` | `SalesReasonReasonType` |  |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `fact_sales`

One row for each order line, internet and reseller together. Key: `channel`, `order_number`, `order_line`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `channel` | `string` |  | Internet or Reseller |
| `order_number` | `string` | `SalesOrderNumber` | An order has one or more lines; count distinct order_number for orders |
| `order_line` | `bigint` | `SalesOrderLineNumber` |  |
| `order_date` | `date` | `OrderDate` |  |
| `order_date_key` | `bigint` | `OrderDateKey` |  |
| `ship_date` | `date` | `ShipDate` |  |
| `product_key` | `bigint` | `ProductKey` |  |
| `customer_key` | `bigint` | `CustomerKey` | Every internet order has one, no reseller order; can be empty |
| `store_key` | `bigint` | `ResellerKey` | Every reseller order has one, no internet order; can be empty |
| `territory_key` | `bigint` | `SalesTerritoryKey` |  |
| `promotion_key` | `bigint` | `PromotionKey` |  |
| `currency_key` | `bigint` | `CurrencyKey` |  |
| `order_quantity` | `bigint` | `OrderQuantity` |  |
| `unit_price` | `decimal(19,4)` | `UnitPrice` | USD |
| `discount_amount` | `decimal(19,4)` | `DiscountAmount` | USD |
| `total_product_cost` | `decimal(19,4)` | `TotalProductCost` | USD, standard cost of the line |
| `sales_amount` | `decimal(19,4)` | `SalesAmount` | USD after discount, before tax and freight |
| `tax_amount` | `decimal(19,4)` | `TaxAmt` | USD |
| `freight` | `decimal(19,4)` | `Freight` | USD |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `fact_sales_reason`

Why a customer bought, one row for each reason of an internet order line. Key: `order_number`, `order_line`, `sales_reason_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `order_number` | `string` | `SalesOrderNumber` |  |
| `order_line` | `bigint` | `SalesOrderLineNumber` |  |
| `sales_reason_key` | `bigint` | `SalesReasonKey` |  |
| `raw_file` | `string` |  | sha256 of the raw file this row came from (table raw_files says where it is) |
| `raw_row` | `bigint` |  | row number in that file; the first row is 1 |

### `monthly_sales`

Month totals for each channel, territory and product subcategory. Key: `month`, `channel`, `territory_key`, `subcategory_key`.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `month` | `string` |  | yyyy-mm of the order date |
| `channel` | `string` |  |  |
| `territory_key` | `bigint` |  |  |
| `subcategory_key` | `bigint` |  | can be empty |
| `total_sales` | `decimal(19,2)` |  | USD; governed metric `total_sales` |
| `total_orders` | `bigint` |  | Never add these up: one order can be in two subcategories; governed metric `total_orders` |
| `total_units` | `bigint` |  | governed metric `total_units` |
| `total_gross_margin` | `decimal(19,2)` |  | USD; governed metric `total_gross_margin` |
| `gross_margin_pct` | `decimal(9,1)` |  | Percent of sales. Never add or average these; can be empty; governed metric `gross_margin_pct` |

## Silver tables

Same columns as the gold table beside it.

| Silver | Gold | From the files |
|---|---|---|
| `calendar` | `dim_date` | DimDate |
| `territory` | `dim_territory` | DimSalesTerritory |
| `geography` | `dim_geography` | DimGeography |
| `category` | `dim_category` | DimProductCategory |
| `subcategory` | `dim_subcategory` | DimProductSubcategory |
| `product` | `dim_product` | DimProduct |
| `customer` | `dim_customer` | DimCustomer |
| `store` | `dim_store` | DimReseller |
| `promotion` | `dim_promotion` | DimPromotion |
| `currency` | `dim_currency` | DimCurrency |
| `sales_reason` | `dim_sales_reason` | DimSalesReason |
| `sales` | `fact_sales` | FactInternetSales, FactResellerSales |
| `sales_order_reason` | `fact_sales_reason` | FactInternetSalesReason |

### `sales_quarantine`

Bad and suspicious rows, waiting for a person. They are in no total.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `source_table` | `string` |  | The source file's table, such as FactResellerSales |
| `raw_file` | `string` |  |  |
| `raw_row` | `bigint` |  |  |
| `reason` | `string` |  | Short code: bad_shape, bad_value, unknown_code, id_conflict, odd_price, odd_market_day. replaced = a correction a person accepted took its place |
| `detail` | `string` |  | Which column, and what was expected. An odd price or day shows the amount; nothing else of the row is shown |

### `sales_repeats`

Rows that say again what an earlier row said. Counted, kept out of every total.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `source_table` | `string` |  |  |
| `raw_file` | `string` |  |  |
| `raw_row` | `bigint` |  |  |
| `first_raw_file` | `string` |  | The row it repeats |
| `first_raw_row` | `bigint` |  |  |

## Ops tables

### `run_balance`

One row for each run that found new data or called a person, published or not.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `run_id` | `string` |  |  |
| `version` | `string` |  |  |
| `status` | `string` |  | published, stopped, unbalanced, refused, held, superseded or failed; unchanged or waiting = nothing to build, a person was called; balanced = not switched yet |
| `started_at` | `string` |  |  |
| `rows_raw` | `bigint` |  |  |
| `rows_silver` | `bigint` |  |  |
| `rows_quarantine` | `bigint` |  |  |
| `rows_repeats` | `bigint` |  |  |
| `rows_gold` | `bigint` |  |  |
| `money_silver` | `string` |  | Sum of sales_amount, exact |
| `money_gold` | `string` |  | Sum of sales_amount, exact |
| `money_monthly` | `string` |  | Sum of monthly_sales.total_sales, each row rounded to the cent |
| `message` | `string` |  | What a person must look at, empty when there is nothing |

### `raw_files`

Every file that landed. A full table that is sent again after a newer one is listed again.

| Column | Type | Name in today's database | Note |
|---|---|---|---|
| `source_table` | `string` |  |  |
| `sha256` | `string` |  |  |
| `source` | `string` |  | The approved sender |
| `file_name` | `string` |  |  |
| `raw_key` | `string` |  | Where the exact copy is, in the same bucket |
| `size_bytes` | `bigint` |  |  |
| `arrived_at` | `string` |  |  |
| `sequence` | `bigint` |  | Order of the files that arrived in one run |
