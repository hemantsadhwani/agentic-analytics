"""A tiny INVENTED company for the sales pipeline's tests: 14 small files in the source's own format."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sales_pipeline.contract import Contract, Source, load_contract
from sales_pipeline.parquet import read_rows, table_key
from sales_pipeline.publish import read_pointer
from sales_pipeline.raw import raw_files
from sales_pipeline.steps import Settings
from sales_pipeline.storage import FolderStore, Store, get_json
from samples.load_adventureworks import SOURCE_COLUMNS

FIRST_DAY = date(2026, 1, 1)
DAYS = 30
TESTER = "store_office"             # an invented sender whose files are not pinned


def open_contract() -> Contract:
    """The real contract, plus one approved sender that may send new files."""
    contract = load_contract()
    sources = {**contract.sources, TESTER: Source(pinned=False, about="invented")}
    return contract.model_copy(update={"sources": sources})


def line(table: str, **values: Any) -> str:
    """One raw line: the given columns, the rest empty."""
    if unknown := set(values) - set(SOURCE_COLUMNS[table]):
        raise KeyError(unknown)
    return "|".join(str(values.get(name, "")) for name in SOURCE_COLUMNS[table])


def _calendar() -> list[str]:
    days = [FIRST_DAY + timedelta(days=n) for n in range(DAYS + 10)]
    return [line("DimDate", DateKey=f"{d:%Y%m%d}", FullDateAlternateKey=d, EnglishDayNameOfWeek=f"{d:%A}",
                 DayNumberOfMonth=d.day, EnglishMonthName=f"{d:%B}", MonthNumberOfYear=d.month,
                 CalendarQuarter=1, CalendarYear=d.year, FiscalQuarter=1, FiscalYear=d.year) for d in days]


def product(key: int, name: str, price: str = "100.0000") -> str:
    return line("DimProduct", ProductKey=key, ProductAlternateKey=f"P-{key}", ProductSubcategoryKey=1,
                EnglishProductName=name, Color="Red", StandardCost="60.0000", ListPrice=price,
                DealerPrice="80.0000")


def sale(number: int, line_number: int = 1, *, day: int = 0, **changes: Any) -> str:
    """One internet order line of 100.00 on day ``day``."""
    when = FIRST_DAY + timedelta(days=day)
    values = {"ProductKey": 1, "OrderDateKey": f"{when:%Y%m%d}", "CustomerKey": 1, "PromotionKey": 1,
              "CurrencyKey": 1, "SalesTerritoryKey": 1, "SalesOrderNumber": f"SO{number}",
              "SalesOrderLineNumber": line_number, "OrderQuantity": 1, "UnitPrice": "100.0000",
              "DiscountAmount": "0.0", "TotalProductCost": "60.0000", "SalesAmount": "100.0000",
              "TaxAmt": "8.0000", "Freight": "2.5000", "OrderDate": f"{when} 00:00:00.000",
              "ShipDate": f"{when} 00:00:00.000"}
    return line("FactInternetSales", **{**values, **changes})


def store_sale(number: int, **changes: Any) -> str:
    """The same line, sold through a reseller shop."""
    fields = dict(zip(SOURCE_COLUMNS["FactInternetSales"], sale(number).split("|"), strict=True))
    fields = {k: v for k, v in fields.items() if k in SOURCE_COLUMNS["FactResellerSales"]}
    return line("FactResellerSales", **{**fields, "ResellerKey": 1, "EmployeeKey": 1, **changes})


def company() -> dict[str, list[str]]:
    """Table -> lines. Internet sales: two orders a day for 30 days."""
    return {
        "DimDate": _calendar(),
        "DimSalesTerritory": [line("DimSalesTerritory", SalesTerritoryKey=1, SalesTerritoryRegion="France",
                                   SalesTerritoryCountry="France", SalesTerritoryGroup="Europe")],
        "DimGeography": [line("DimGeography", GeographyKey=1, City="Lyon", StateProvinceName="Rhone",
                              EnglishCountryRegionName="France", PostalCode="69001", SalesTerritoryKey=1)],
        "DimProductCategory": [line("DimProductCategory", ProductCategoryKey=1,
                                    EnglishProductCategoryName="Accessories")],
        "DimProductSubcategory": [line("DimProductSubcategory", ProductSubcategoryKey=1,
                                       EnglishProductSubcategoryName="Helmets", ProductCategoryKey=1)],
        "DimProduct": [product(1, "Red Helmet"), product(2, "Blue Helmet")],
        "DimCustomer": [line("DimCustomer", CustomerKey=1, GeographyKey=1, FirstName="Invented",
                             LastName="Person", MaritalStatus="S", Gender="F", YearlyIncome="1000.0000",
                             TotalChildren=0, EnglishEducation="Bachelors", EnglishOccupation="Clerical",
                             HouseOwnerFlag=0, NumberCarsOwned=0, DateFirstPurchase=FIRST_DAY,
                             CommuteDistance="0-1 Miles")],
        "DimReseller": [line("DimReseller", ResellerKey=1, GeographyKey=1, BusinessType="Warehouse",
                             ResellerName="Invented Bikes", NumberEmployees=5, ProductLine="Road",
                             AnnualSales="5000.0000", YearOpened=1999)],
        "DimPromotion": [line("DimPromotion", PromotionKey=1, EnglishPromotionName="No Discount",
                              DiscountPct="0.0", EnglishPromotionType="No Discount",
                              EnglishPromotionCategory="No Discount", StartDate=FIRST_DAY,
                              EndDate=FIRST_DAY)],
        "DimCurrency": [line("DimCurrency", CurrencyKey=1, CurrencyAlternateKey="EUR", CurrencyName="Euro")],
        "DimSalesReason": [line("DimSalesReason", SalesReasonKey=1, SalesReasonName="Price",
                                SalesReasonReasonType="Other")],
        "FactInternetSales": [sale(1000 + 2 * d + n, day=d) for d in range(DAYS) for n in range(2)],
        "FactResellerSales": [store_sale(5000 + n) for n in range(30)],
        "FactInternetSalesReason": [line("FactInternetSalesReason", SalesOrderNumber="SO1000",
                                         SalesOrderLineNumber=1, SalesReasonKey=1)],
    }


def send(store: Store, table: str, lines: list[str], folder: str = "a", source: str = TESTER) -> None:
    """The sender puts one file into ``incoming/``."""
    data = ("\n".join(lines) + "\n").encode("utf-8")
    store.put(f"incoming/{source}/{folder}/{table}.csv", data, "text/csv")


def settings(folder: Path, files: dict[str, list[str]] | None = None) -> Settings:
    """A pipeline on an empty folder, with the invented company waiting in ``incoming/``."""
    store = FolderStore(folder)
    for table, lines in (company() if files is None else files).items():
        send(store, table, lines)
    return Settings(store, open_contract())


def live_version(store: Store) -> str:
    live = read_pointer(store).live
    assert live is not None
    return live.version


def rows(store: Store, layer: str, table: str, version: str | None = None) -> list[dict[str, Any]]:
    return read_rows(store, table_key(layer, version or live_version(store), table))


def state_of(number: int) -> dict[str, Any]:
    return {"run_id": f"run-{number}", "started_at": f"2026-12-28T0{number}:00:00.000+00:00"}


def record(pipeline: Settings, number: int) -> dict[str, Any]:
    """The run's row in ``run_balance``."""
    return get_json(pipeline.store, f"ops/run_balance/run-{number}.json") or {}


def newest_file_id(store: Store) -> str:
    return raw_files(store)[-1].id


def file_id(store: Store, table: str) -> str:
    return next(f.id for f in raw_files(store) if f.source_table == table)
