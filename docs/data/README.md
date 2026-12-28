# Data: what is in the AdventureWorks sales warehouse?

**In one line:** Microsoft's free sample database for a bicycle company, loaded with four safety habits.

## The idea
The assistant runs on AdventureWorks DW, a free sample from Microsoft.
It is about a made-up bicycle company.
It is public, so every demo can be shown without private data.
Sales lines sit in the middle; products, customers and places sit around them.
No row-level security on sales rows is built yet.

## Picture

```mermaid
flowchart LR
    S[Sales lines] -- points to --> P[Product]
    S -- points to --> C[Customer or reseller]
    S -- points to --> T[Sales territory]
    S -- points to --> D[Date]
    P -- belongs to --> G[Subcategory and category]
```

## How it works here
- Internet orders run from 29 Dec 2010 to 28 Jan 2014. Reseller orders end on 29 Nov 2013.
- There are two sales channels: internet customers and reseller shops.
- A view, `FactSales`, puts both channels' sales lines in one shape.
- 14 tables are loaded, from one fixed version of Microsoft's files.
- Personal data (names, e-mails, phones, addresses, birth dates) is not loaded.
- File fingerprints are checked before loading, and table links after.
- The same files can go through raw, silver and gold ([ADR-0047](../adr/0047-sales-data-pipeline.md)). Those tables are
  on [their own page](sales_tables.md). The site does not read them yet.

## Try it

```
python samples/load_adventureworks.py
```

## New words

| Word | Meaning |
|---|---|
| data warehouse (DW) | A database built for questions like "sales by region by month". |
| star schema | A layout: event tables in the middle, describing tables around them. |
| fact table | One row per business event, such as one sales line. |
| dimension table | Describes things in an event: product, customer, territory. |
| view | A saved query that looks like a table. |
| reseller | A shop that buys bikes to sell them on. |
| row-level security | The database shows each user only the rows they may see. |
| fingerprint (sha256) | A short code made from a file. Any change gives a different code. |
| licence (MIT) | The terms of use. MIT lets anyone use and share the data. |

<details>
<summary>More detail (open when you need it)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

The assistant runs on **AdventureWorks DW**, Microsoft's sample data warehouse for a fictional
bicycle manufacturer. It is public and MIT licensed, so every question, report and demo can be
shown without any private or client data.

### Why this dataset

* **Multi-year:** orders from 29 Dec 2010 to 28 Jan 2014 (internet) and 29 Nov 2013 (reseller).
* **Joined, interdependent tables:** a star schema, the shape of a real sales warehouse.
* **Two sales channels:** internet sales to customers, and reseller sales to shops.
* **Territories as tenants:** ten sales territories in three groups, used for row-level security
  (a Northwest manager sees only Northwest).
* **Product descriptions:** real text for the document side of the chatbot.

### Star schema, in one line

*Fact* tables hold events (one row per sales line). *Dimension* tables describe them (product,
customer, territory, date). Facts point to dimensions by keys.

```mermaid
erDiagram
    FactInternetSales }o--|| DimProduct : ProductKey
    FactInternetSales }o--|| DimCustomer : CustomerKey
    FactInternetSales }o--|| DimDate : "OrderDateKey = DateKey"
    FactInternetSales }o--|| DimSalesTerritory : SalesTerritoryKey
    FactInternetSales }o--|| DimPromotion : PromotionKey
    FactInternetSales }o--|| DimCurrency : CurrencyKey
    FactResellerSales }o--|| DimProduct : ProductKey
    FactResellerSales }o--|| DimReseller : ResellerKey
    FactResellerSales }o--|| DimDate : "OrderDateKey = DateKey"
    FactResellerSales }o--|| DimSalesTerritory : SalesTerritoryKey
    FactResellerSales }o--|| DimPromotion : PromotionKey
    FactResellerSales }o--|| DimCurrency : CurrencyKey
    FactInternetSalesReason }o--|| DimSalesReason : SalesReasonKey
    DimProduct }o--|| DimProductSubcategory : ProductSubcategoryKey
    DimProductSubcategory }o--|| DimProductCategory : ProductCategoryKey
    DimCustomer }o--|| DimGeography : GeographyKey
    DimReseller }o--|| DimGeography : GeographyKey
    DimGeography }o--|| DimSalesTerritory : SalesTerritoryKey
```

### Tables

| Table | Rows | What one row is |
|---|---:|---|
| FactInternetSales | 60,398 | one line of an online order |
| FactResellerSales | 60,855 | one line of an order from a reseller shop |
| FactInternetSalesReason | 64,515 | a reason a customer gave for an online order line |
| DimProduct | 606 | a product (e.g. "Mountain-200 Black, 38") with its price and description |
| DimProductSubcategory | 37 | e.g. Mountain Bikes, Helmets |
| DimProductCategory | 4 | Bikes, Components, Clothing, Accessories |
| DimCustomer | 18,484 | an online customer (no personal data loaded: see below) |
| DimReseller | 701 | a reseller shop |
| DimGeography | 655 | a city, state and country |
| DimSalesTerritory | 11 | Northwest, Northeast, Central, Southwest, Southeast, Canada, France, Germany, United Kingdom, Australia (plus "NA") |
| DimDate | 3,652 | a calendar day with month, quarter and fiscal year |
| DimPromotion | 16 | a discount campaign |
| DimCurrency | 105 | a currency |
| DimSalesReason | 10 | e.g. Price, Quality, Promotion |

### How it is loaded: four enterprise habits

The loader is [`samples/load_adventureworks.py`](../../samples/load_adventureworks.py).

1. **Pinned source (lineage).** Files come from `github.com/microsoft/sql-server-samples` at commit
   `b47eadc85277f72843647223cde53aa1b85ffcb8`, so everyone builds the same data.
2. **Checksums.** Every file's sha256 is checked before loading; a changed file is refused.
3. **Data minimisation.** Customer names, e-mail addresses, phone numbers, street addresses and
   birth dates are **not loaded**. The assistant cannot leak data the warehouse view never held.
   Product photos and non-English text columns are also dropped.
4. **Integrity.** Foreign keys are declared and checked (`PRAGMA foreign_key_check`) after the
   load; the schema graph finds all 18 join paths from them.

### Licence

AdventureWorks sample data: MIT License, "Microsoft SQL Server Sample Code", Copyright (c)
Microsoft Corporation.

</details>
