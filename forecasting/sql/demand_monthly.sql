SELECT
    substr(s.OrderDate, 1, 7)       AS period,
    lower(s.Channel)                AS channel,
    c.EnglishProductCategoryName    AS category,
    t.SalesTerritoryRegion          AS territory,
    SUM(s.OrderQuantity)            AS units
FROM FactSales AS s
JOIN DimProduct AS p             ON p.ProductKey = s.ProductKey
JOIN DimProductSubcategory AS sc ON sc.ProductSubcategoryKey = p.ProductSubcategoryKey
JOIN DimProductCategory AS c     ON c.ProductCategoryKey = sc.ProductCategoryKey
JOIN DimSalesTerritory AS t      ON t.SalesTerritoryKey = s.SalesTerritoryKey
GROUP BY period, channel, category, territory
ORDER BY period, channel, category, territory
