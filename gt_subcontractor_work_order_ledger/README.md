# Subcontractor Work Order Ledger

Odoo 20 Community · Phase 2

Certification is available. Subcontractor billing protection is not yet active.
Install with Project, Purchase, Accounting and Mail. Assign ledger roles separately
from native access to the relevant purchases, projects, vendors and products.
Officers edit drafts. Managers check and cancel drafts and archive cancelled
headers. Administrators combine both roles. Reader roles see company scope
including prices. Native source access is required for source validation.
Use the Evidence field on each measurement. Chatter files are not certification evidence.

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

The installation and company creation hooks provision the four numbered
sequences per company with elevated sequence access. Allocation uses the
caller's rights, exact company and standard PostgreSQL sequences. Gaps are
expected. Standard foreign keys restrict deletion of referenced sources.

## Preparing and certifying work

1. A Project Manager checks coverage and selects Prepare Scope. Commercial
   fields freeze while the contract stays in draft. Unprepare requires no
   submitted or certified documents, including archived certificates.
   Resolve mismatches at source. Never refresh a frozen package.
2. A Site Engineer selects the prepared contract, work order and an independent
   manager with native purchase and project access. The preparer also needs
   native read rights for commercial checks. Use the exact supplier document
   number, a measurement date and, optionally, the full measurement period.
3. Enter one cumulative reading per package and open each row to attach files.
   Saved identities are reserved permanently, even if cancelled or rejected.
   References retain punctuation. Case folding and collapsed whitespace define
   uniqueness within a subcontract for documents and a package for measurements.
   Package and contract IDs each identify a single company. If an identity
   itself is wrong, cancel the draft and record a new, distinct source.
4. Submit for review. Any authorized independent manager may review. For a
   partial award enter the accepted cumulative quantity and reviewer notes.
   Reject with reasons or withdraw to change submitted measurements. Return
   rejected records to draft and resubmit under the same identities.
5. Use Create Correction on a certified source. A manager prepares and submits
   a separately evidenced target cumulative reading for each affected package.
   A different manager must certify it. Corrections are accepted exactly or
   returned for revision. Measurement date never determines ledger ordering.

Files are append-only, including draft uploads. Each upload belongs to one
measurement. Repeat the upload on each applicable line. Named PDF, JPEG, PNG,
TXT, CSV and XLSX files up to 20 MiB are checked for allowed type and SHA-256
integrity. File checks are not malware scanning. No application safeguard
can prevent unrestricted database or server administrators from changing data.
Reference checks cannot establish the truth of physical measurements.

## Ledger and Phase 3 handover

The authority is gt.swol.certificate.line on certified parents, including
archived parents. Use immutable line IDs for allocations and the certificate ID
for the document. Sum certified_delta_qty per package, rounded with its UoM.
Sum signed certified_delta_amount across a single currency. Each amount is
the difference between currency-rounded cumulative values at the frozen rate.
This telescopes to the original package value at completion. Order and contract
percentages are value weighted. Package progress is quantity based.

Lock the contract with _lock_scope(), then any certificate headers, then
_lock_packages() for the full package set before financial decisions.
Preparation also locks the purchase before packages. Each lock set is sorted
by ID. The SQL row touch forces a new PostgreSQL row version even on child-only
changes. Under repeatable read, a waiting transaction with an obsolete snapshot
must retry the entire transaction. Re-read grouped approved events after locking.
Compare both baseline quantity and latest event ID. Append version max + 1.
Unique package and sequence pairs guard against duplicate events. Unsubmitted
rows have no sequence. No scheduled summary is required.

Phase 3 must extend Measurement._check_correction under these same locks.
Re-read protected reservations and billed allocations at both package and
source-event level. Reject any change that would leave less effective certified
work than protected allocations. Reserve once with stable claim identities
and enforce the invariant in both directions. No allocation capacity is
available from this version. Phase 4 must revalidate scope and reconcile
pre-existing vendor bills before activation.

## Later control requirements

Introduce active, on-hold and closed states only alongside accounting controls.
Retain the prepared commercial scope and the full certification history at activation.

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
