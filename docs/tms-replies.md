# What the courier system really sends

Recorded on the sandbox on 24 December 2026, with 28 calls. Names, phones, addresses and numbers below are invented; field names and codes are real. Requests are on the [docs page](https://d2fx6o52qv8n2b.cloudfront.net/).

**Create a key:** `POST /v1/sandbox/tenants {"name"}` returns 201 with `tenant_id`, `api_key`, `ndr_events`.

**List:** `GET /v1/ndr?status=open&page=1&per_page=50`

```json
{"data": [{"ndr_id": "NDRX1", "awb": "DLVX1", "brand": "Plum", "reason_code": "CUSTOMER_NOT_REACHABLE",
  "courier_remark": "Phone switched off, no answer at door", "attempt_no": 2,
  "attempted_at": "2026-12-21T03:08:00.062Z", "payment_mode": "COD", "cod_amount": 399,
  "customer": {"name": "Test Person", "phone": "0000000001", "preferred_language": null},
  "address": {"line1": "1 Old Lane", "city": "Pune", "pincode": "411001"},
  "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}]}],
 "page": 1, "per_page": 50, "total": 2000, "next_page": 2}
```

- `?awb=` returns the same shape with one row, plus `"status": "open"` or `"closed"`. The plain list has no `status` field.
- An unknown AWB here is 200 with an empty `data`. On `/v1/shipments/{awb}` it is 404.

**Shipment:** `GET /v1/shipments/{awb}`

```json
{"awb": "DLVX1", "brand": "Plum", "status": "NDR", "payment_mode": "COD", "cod_amount": 399,
 "address": {"line1": "1 Old Lane", "city": "Pune", "pincode": "411001"},
 "next_attempt": null, "opted_out": false,
 "timeline": [{"at": "2026-12-21T03:08:00.062Z", "event": "DELIVERY_FAILED", "detail": "CUSTOMER_NOT_REACHABLE"}]}
```

`payment_link` appears here only after a payment change. `address.landmark` appears only after an address change.

**Every write** answers 200 with the shipment's new state, and no timeline:

```json
{"awb": "DLVX1", "status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-25", "slot": "evening"},
 "address": {"line1": "1 Old Lane", "city": "Pune", "pincode": "411001"},
 "payment_mode": "COD", "payment_link": null, "opted_out": false}
```

| Write | `status` after | New timeline entry: `event`, `detail` |
|---|---|---|
| `reattempt` | `REATTEMPT_SCHEDULED` | `REATTEMPT_SCHEDULED`, `2026-12-25 evening` |
| `address` | `NDR` | `ADDRESS_UPDATED`, `<line1>, <pincode>`. **Holds the address: mask it** |
| `payment-mode` | `NDR`, with `payment_mode` `PREPAID_PENDING` | `PAYMENT_LINK_SENT`, the link |
| `rto` | `RTO_CONFIRMED` | `RTO_CONFIRMED`, the reason |
| `opt-out` | unchanged, with `opted_out` true | `CUSTOMER_OPTED_OUT`, empty |

**Errors** are always `{"error": {"code": "...", "message": "..."}}`.

| Status | Code | When |
|---|---|---|
| 401 | `UNAUTHORIZED` | Missing or wrong key |
| 404 | `NOT_FOUND` | No such shipment |
| 409 | `OPTED_OUT` | Any other write after an opt-out |
| 422 | `SUNDAY`, `BAD_DATE`, `BAD_SLOT` | Re-attempt not allowed. A Sunday inside the window gives `SUNDAY` |
| 422 | `BAD_PINCODE`, `NOT_SERVICEABLE` | Address refused |
| 429 | not seen | Has `Retry-After`, says the docs page |
| 500 | `INTERNAL` | Random: 2 of 28 calls. No `Retry-After` |

**Pincode:** `GET /v1/pincodes/{pin}` returns `{"pincode", "valid", "serviceable"}`. `12345` gives false and false. `999999` gives true and false.

Two traps: an address with a pincode from another city is accepted and keeps the old city, and the API accepts a slot that has already started, a re-attempt after a return, and an address with no landmark. Our code blocks the last three.
