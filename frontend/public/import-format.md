# Kosh normalized statement v1

This is a manual normalization boundary, not a broker export parser. Supply UTF-8 CSV in INR and an independent reported snapshot. Retain the original statement separately. Kosh stores the exact supplied CSV and its hash; this does not independently verify its authenticity or completeness. Never substitute sample instruments for your actual securities.

Statement header (exact order):
version,event_id,date,type,instrument,quantity,amount,fee,currency,basis,corrects

Version: kosh-statement-v1. ISO dates in effective-date order. Unique stable event IDs. Gross amounts, separate fees, explicit INR. Supported event types: opening_cash, opening_holding, purchase, sale, deposit, withdrawal, distribution, fee, correction. Kosh records past facts only. It cannot execute a purchase or sale.

For an Indian security use ISIN: followed by its 12-character Indian ISIN with a valid checksum, e.g. ISIN:INE002A01018. The identifier is retained exactly, with source and currency. Kosh does not independently resolve/verify its name or supply a current price. Unsupported/ambiguous tickers and names are refused. Only the four KOSH- sample IDs are allowed in separate demo books. Real and sample holdings cannot mix.

An opening_holding quantity may have blank basis if it is unknown. A missing opening_cash amount is unknown, not zero. Purchase/sale quantities and amounts must be positive; fees cannot be negative. A sale cannot exceed recorded units. A cash correction must reference an existing event through corrects. Unhandled corporate actions stay unsupported.

Snapshot header (exact order):
version,date,kind,instrument,value,currency

Version: kosh-snapshot-v1. kind is cash (blank instrument) or holding (explicit identity). value is cash INR or held units, not a price. At least one independent observation is required. Reconciliation compares that observation against reconstructed facts; acknowledging a discrepancy does not correct it.

No mark-to-market price ingestion exists for imported real identities in this release. Their market value, total denominator and goal projection remain unavailable. Quantities, supplied basis, cash facts and chosen goals are still useful and inspectable. No PDF/OCR, foreign currency, authenticated broker import or account sync is claimed.
