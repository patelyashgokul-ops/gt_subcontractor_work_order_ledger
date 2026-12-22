# Subcontractor Work Order Ledger

Odoo 20 Community · Phase 3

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

The installation and company creation hooks provision the five numbered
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

## Certification ledger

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

## Running account claims

Subcontract Accountants register a unique supplier reference against one prepared
agreement. Assign native project and purchase read access separately to users
who validate commercial sources. Company sequences generate CLM/year/number.
Case folding and whitespace normalization apply within a company and agreement,
including cancelled and archived documents. Punctuation and displayed input
are preserved. A repeated reference for the commercial supplier on another
agreement triggers review. Identical partial quantities alone are legitimate.

Use one line per package, across any active orders of this agreement. Enter
only the incremental request, at unit precision, and the supplier's rate.
Attach a named supplier document, statement, reconciliation, correspondence
or signed request through Evidence. Chatter attachments do not qualify.
Use Validate to refresh the FIFO preview. Submit to a separate Claim Reviewer.
Reviewers can revalidate to persist current exceptions. A failed approval
rolls back its changes. Reject with a reason or withdraw and revise the
same document. Saved package identities and evidence are append-only.
Cancel an incorrect identity with a reason and register a distinct reference.
All registered claims keep their agreement frozen.

The reviewed baseline is retained on each line and in submission history.
An approval requires a current baseline and exact agreement rate, including
for lower supplier rates. Approving acknowledges any cross-agreement warning.
Stale lines require resubmission. The subcontract administrator can archive
an approval without releasing anything. Only Cancel and release with a reason
restores the full protected quantity. The approved snapshot remains visible.
The claim register and allocation history are company ledger data. Supporting
files are restricted to accountants, reviewers, administrators and auditors.

## Financial policy and Phase 4 handover

gt.swol.allocation links claim_line_id to certificate_line_id. Each points to
one header and the same frozen package. Sum allocated_qty and allocated_amount
on reserved rows only. The immutable approved amount on the claim line equals
its allocation total. Count every allocation once for creation and again for
release to derive a monotonic package reservation version. Aggregate money
within each agreement currency. Never sum physical quantities across units.

Consume positive approved deltas FIFO by certification sequence. Package-wide
negative corrections first reduce free capacity of the referenced measurement,
then newest remaining sources. Each gt.swol.certification.adjustment links
both events, with positive reduction amounts representing the magnitude of
the signed change. Upgrade repeats this rule chronologically and fails closed
on missing origins or insufficient capacity. Protected allocations never move.
Positive correction deltas are ordinary FIFO sources.

Round incremental quantity times rate in purchase currency per line. Assign
rounded pieces in source order, capped at remaining value, and give the last
source the residual. Apply the same residual policy to correction magnitudes.
Package money is the ceiling, even for fractional claims. Consolidate or
revise incompatible rounded requests. Release exact original pieces.
Excess exposure uses excess units at agreement rate. Rate exposure uses the
positive premium on all requested units, so the same premium is counted once.

Acquire contract, document header and sorted package locks before validation.
Use the same row-version protocol as certification. Retry the whole transaction
on serialization failure. Recompute current events and allocations. Use
_validate_claim for preapproval and _verify_reservations under locks for
downstream checks. Extend _check_downstream before enabling billing. Block
release on accounting dependencies. Bill cancellation or a credit must never
implicitly release work.

Phase 4 must reconcile pre-existing bills before activation, generate standard
account.move drafts idempotently, link account.move.line to claim, purchase
line and allocations, recheck scope, subtotals and reservations at posting,
and protect native purchase and managed-service billing routes. Handle draft
cancellation, posted reversals, partial credits and controlled full replacement
separately. Only accounting documents establish actual balances. Billing
protection remains inactive.
