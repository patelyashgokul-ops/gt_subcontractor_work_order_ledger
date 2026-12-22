# Subcontractor Work Order Ledger

Development foundation for Odoo 20 Community. No activation or billing protection.
Install with Project, Purchase, Accounting and Mail. Assign ledger roles separately
from native access to the relevant purchases, projects, vendors and products.
Officers edit drafts. Managers check and cancel drafts and archive cancelled
headers. Administrators combine both roles. Reader roles see company scope
including prices. Native source access is required for source validation.
Use standard private chatter attachments. Do not share public file links.

## Draft policy

Use one confirmed service PO per agreement with the exact PO supplier,
company-specific project and one currency. Each site or zone must have a
different PO line. Use positive quantities and prices, no discounts or included
taxes. Enable the service unit in Odoo before enrollment. Package amounts are
rounded in PO currency before summing. Use Check Draft to verify coverage and
Refresh Purchase Values to accept an individual changed source. Correct a
changed supplier or currency at source or remove unused draft scope and
recreate it. Cancelled orders keep packages and their values but contribute
zero to draft totals. Archiving changes no amounts or identities. Cancelled
scope retains its PO and line reservations. No reopening or copies.

The installation and company creation hooks provision only the two numbered
sequences per company with elevated sequence access. Allocation uses the
caller's rights, exact company and standard PostgreSQL sequences. Gaps are
expected. Standard foreign keys restrict deletion of referenced sources.

## Later control requirements

Introduce active, on-hold and closed states only alongside accounting controls.
At activation freeze commercial snapshots, protect PO scope against reassignment,
editing, deletion and cancellation, and serialize scope changes. Preserve stable
package identities, site evidence and measurement references. Approved cumulative
measurements can produce only the incremental accepted quantity, with no repeat
credit. Approved certificates are immutable. Correct through later audited records.

Keep original supplier claim references and prevent duplicates. Allocate only
available approved certificate quantity. Approval reserves it before posting.
Serialize competing allocations and make bill creation idempotent. Preserve
purchase line and allocation links on account.move lines. Revalidate approved
claims at final posting. Control native purchase billing and manual bills using
managed lines or dedicated managed service products. Protect product enrollment
and configuration in the same release. Leave unrelated billing alone.
An unrelated unmanaged product without a recognizable reference can conceal
work. Universal fraud detection is outside scope.

Use account.move as the sole accounting source. Partial credits reduce financial
exposure without reopening physical quantities. Full replacement requires an
authorized, audited correction. Later demo target only: 5,000 ft² certified less
3,000 allocated leaves 2,000. A 2,500 request exceeds capacity by 500 ft² or
INR 60,000. This scenario is not implemented.
