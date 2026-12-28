# Table catalogue

## Table dim_date
One row for each calendar day.
- date_key (bigint) - The day as yyyymmdd; joins to fact_sales.order_date_key
- calendar_date (date)
- day_name (string)
- day_of_month (bigint)
- month_name (string)
- month_number (bigint)
- calendar_quarter (bigint)
- calendar_year (bigint)
- fiscal_quarter (bigint)
- fiscal_year (bigint)

## Table dim_territory
Sales territories, their country and their group of countries. A market is a territory in one channel.
- territory_key (bigint)
- territory_name (string) - Such as Northwest or France
- country (string)
- territory_group (string) - North America, Europe or Pacific

## Table dim_geography
Cities of customers and stores.
- geography_key (bigint)
- city (string)
- state_province (string)
- country (string)
- postal_code (string)
- territory_key (bigint)

## Table dim_category
Product categories: Bikes, Components, Clothing, Accessories.
- category_key (bigint)
- category_name (string)

## Table dim_subcategory
Product subcategories, such as Helmets or Mountain Bikes.
- subcategory_key (bigint)
- subcategory_name (string)
- category_key (bigint)

## Table dim_product
Products. One product code can have several product_key rows, one for each price period.
- product_key (bigint) - The one id of a product row; joins to fact_sales
- product_code (string) - The business code, such as HL-U509-R
- subcategory_key (bigint)
- product_name (string)
- color (string)
- standard_cost (decimal(19,4)) - USD
- list_price (decimal(19,4)) - USD
- dealer_price (decimal(19,4)) - USD
- size (string)
- product_line (string)
- class (string)
- style (string)
- model_name (string)
- description (string)
- status (string) - Current, or empty for an old price period

## Table dim_store
Reseller shops that buy bikes to sell them on.
- store_key (bigint) - The one id of a store; joins to fact_sales
- geography_key (bigint)
- business_type (string)
- store_name (string)
- number_employees (bigint)
- product_line (string)
- annual_sales (decimal(19,4)) - The shop's own yearly sales in USD, not ours to it
- year_opened (bigint)

## Table dim_promotion
Discount campaigns. Row 1 is "No Discount".
- promotion_key (bigint)
- promotion_name (string)
- discount_pct (decimal(9,4)) - 0.02 means 2 percent
- promotion_type (string)
- promotion_category (string)
- start_date (date)
- end_date (date)

## Table dim_currency
Currencies of orders. The money columns are not converted.
- currency_key (bigint)
- currency_code (string)
- currency_name (string)

## Table dim_sales_reason
Reasons an internet customer can give for buying.
- sales_reason_key (bigint)
- sales_reason_name (string)
- sales_reason_type (string)

## Table fact_sales
One row for each order line, internet and reseller together.
- channel (string) - Internet or Reseller
- order_number (string) - An order has one or more lines; count distinct order_number for orders
- order_line (bigint)
- order_date (date)
- order_date_key (bigint)
- ship_date (date)
- product_key (bigint)
- customer_key (bigint) - Every internet order has one, no reseller order
- store_key (bigint) - Every reseller order has one, no internet order
- territory_key (bigint)
- promotion_key (bigint)
- currency_key (bigint)
- order_quantity (bigint)
- unit_price (decimal(19,4)) - USD
- discount_amount (decimal(19,4)) - USD
- total_product_cost (decimal(19,4)) - USD, standard cost of the line
- sales_amount (decimal(19,4)) - USD after discount, before tax and freight
- tax_amount (decimal(19,4)) - USD
- freight (decimal(19,4)) - USD

## Table fact_sales_reason
Why a customer bought, one row for each reason of an internet order line.
- order_number (string)
- order_line (bigint)
- sales_reason_key (bigint)

## Product categories
- Accessories
- Bikes
- Clothing
- Components

## Product subcategories
- Bib-Shorts
- Bike Racks
- Bike Stands
- Bottles and Cages
- Bottom Brackets
- Brakes
- Caps
- Chains
- Cleaners
- Cranksets
- Derailleurs
- Fenders
- Forks
- Gloves
- Handlebars
- Headsets
- Helmets
- Hydration Packs
- Jerseys
- Lights
- Locks
- Mountain Bikes
- Mountain Frames
- Panniers
- Pedals
- Pumps
- Road Bikes
- Road Frames
- Saddles
- Shorts
- Socks
- Tights
- Tires and Tubes
- Touring Bikes
- Touring Frames
- Vests
- Wheels

## Sales territories (region, country, group)
- Australia, Australia, Pacific
- Canada, Canada, North America
- Central, United States, North America
- France, France, Europe
- Germany, Germany, Europe
- Northeast, United States, North America
- Northwest, United States, North America
- Southeast, United States, North America
- Southwest, United States, North America
- United Kingdom, United Kingdom, Europe

## Promotion types
- Discontinued Product
- Excess Inventory
- New Product
- No Discount
- Seasonal Discount
- Volume Discount
