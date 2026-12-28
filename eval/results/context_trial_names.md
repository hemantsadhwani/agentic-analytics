# Table catalogue

## Table dim_date
- date_key (bigint)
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
- territory_key (bigint)
- territory_name (string)
- country (string)
- territory_group (string)

## Table dim_geography
- geography_key (bigint)
- city (string)
- state_province (string)
- country (string)
- postal_code (string)
- territory_key (bigint)

## Table dim_category
- category_key (bigint)
- category_name (string)

## Table dim_subcategory
- subcategory_key (bigint)
- subcategory_name (string)
- category_key (bigint)

## Table dim_product
- product_key (bigint)
- product_code (string)
- subcategory_key (bigint)
- product_name (string)
- color (string)
- standard_cost (decimal(19,4))
- list_price (decimal(19,4))
- dealer_price (decimal(19,4))
- size (string)
- product_line (string)
- class (string)
- style (string)
- model_name (string)
- description (string)
- status (string)

## Table dim_store
- store_key (bigint)
- geography_key (bigint)
- business_type (string)
- store_name (string)
- number_employees (bigint)
- product_line (string)
- annual_sales (decimal(19,4))
- year_opened (bigint)

## Table dim_promotion
- promotion_key (bigint)
- promotion_name (string)
- discount_pct (decimal(9,4))
- promotion_type (string)
- promotion_category (string)
- start_date (date)
- end_date (date)

## Table dim_currency
- currency_key (bigint)
- currency_code (string)
- currency_name (string)

## Table dim_sales_reason
- sales_reason_key (bigint)
- sales_reason_name (string)
- sales_reason_type (string)

## Table fact_sales
- channel (string)
- order_number (string)
- order_line (bigint)
- order_date (date)
- order_date_key (bigint)
- ship_date (date)
- product_key (bigint)
- customer_key (bigint)
- store_key (bigint)
- territory_key (bigint)
- promotion_key (bigint)
- currency_key (bigint)
- order_quantity (bigint)
- unit_price (decimal(19,4))
- discount_amount (decimal(19,4))
- total_product_cost (decimal(19,4))
- sales_amount (decimal(19,4))
- tax_amount (decimal(19,4))
- freight (decimal(19,4))

## Table fact_sales_reason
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
