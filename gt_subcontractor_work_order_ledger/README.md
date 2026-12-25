# Subcontractor Work Order Ledger

Odoo 20 Community only · Golok Technology · [Support](mailto:patelyash.gokul@gmail.com)

Track the work certified on site, reserve it against supplier claims and reconcile
native bills and credits without counting the same work twice.

## First agreement

1. Place `gt_subcontractor_work_order_ledger` on the addons path, restart Odoo,
   update the Apps list and install **Subcontractor Work Order Ledger**. Configure
   the company chart, payable and expense accounts, purchase journal, tax rules
   and document layout. Check PDF rendering before production use.
2. Assign company and project access in Settings → Users. Give the Work Order
   Officer purchase access, the Site Engineer and Project Manager access to the
   underlying project and purchase, and the Subcontract Accountant native billing
   rights. Use a separate Claim Reviewer. The Subcontract Administrator handles
   enrollment and releases. The Auditor reads records within permitted companies.
   Keep preparers and approvers separate even for administrators.
3. Create a new company-specific service product with purchase enabled and bill
   control on ordered quantities. Confirm a dedicated PO with a line for each
   work package. In Subcontractor Ledger create an agreement for that vendor,
   project and PO. Create work orders, then select each purchase line once in a
   package and assign a unique code. Check coverage and prepare the scope.
4. Activate a clean agreement before normal site work. You may also certify and
   reserve against prepared scope before activation. Resolve any prior billing
   first. The module does not migrate earlier transactions. Follow the certification
   and claim steps below. Payments remain a separate native accounting action.

## Troubleshooting

| Symptom | Resolution |
|---|---|
| Activation fails | Check the active company, administrator and native rights, ordered service policy, expense and payable accounts, journal and complete PO coverage. Inspect drafts, cancelled moves and credits as well as posted bills. Use a genuinely new dedicated service and PO for new work if history or another enrollment exists. |
| Measurement or claim cannot be submitted | Check dates, reviewer and named evidence. Add a corrected file separately. Search archived records for matching references before entering a new document. |
| Stale baseline or insufficient capacity | Refresh, review intervening events and submit again through the permitted workflow. A correction must leave enough quantity and value for all protected allocations. |
| Claim blocked | Review the exception, return it with reasons and correct the requested rate or quantity. Revalidate and resubmit. Wait for independent certification of additional work. |
| PO or manual bill blocked | Open the approved claim. Use its existing bill or generate it once. Check the vendor, purchase origin and supplier reference. |
| Posting, credit or replacement fails | Check access, period locks, taxes and source accounts. Credit only the outstanding original quantity and value. Cancel a never-posted draft through the claim or fully reverse a posted bill before replacement. Posted history prevents releasing the physical reservation. |
| Missing balances or access denied | Select the document company and currency, check filters and ask your administrator to verify company membership, role and native rights. Use matching company records throughout. |
| PDF unavailable | Ask the server administrator to verify the report engine, renderer path, report URL and access to the underlying records. |

## Data retention

Back up the database and filestore together and preserve required documents
before uninstalling. Uninstall removes custom records, controls and links.
Keep an installation with financial history available for audit. Do not uninstall
to resolve a blocked transaction. Application controls cannot prevent direct
database administrator changes or reliably identify deliberately concealed bills
using unrelated accounts, products and references.

Preparing scope does not activate billing. Only explicitly enrolled agreements control supplier billing.
Install with Project, Purchase, Accounting and Mail. Assign ledger roles separately
from native access to the relevant purchases, projects, vendors and products.
Officers edit drafts. Managers check and cancel drafts and archive cancelled
headers. Administrators combine both roles. Reader roles see company scope
including prices. Native source access is required for source validation.
Use the Evidence field on each measurement. Chatter files are not certification evidence.

## Subcontractor Control Center

Open Subcontractor Ledger → Dashboard. Select one enabled company and one
contract currency. Switch the active companies in Odoo first if a company
is missing. The company currency is preferred when found on prepared
agreements. Project, subcontractor, agreement and lifecycle narrow the
current position. Refresh after changing a source document.

The active count includes only active agreements. Production balances
include active, held and closed agreements within the selection, including
archived history. Prepared drafts have their own link and unprepared drafts
are excluded. An unused cancellation has no production work. Lifecycle
filters can exclude earlier agreements. There is no historical date cutoff.

* Contracted value comes from the frozen packages on non-cancelled orders.
  Certified value adds the signed amounts of certified events. Completion
  divides certified value by contracted value across the group.
* Protected value includes unreleased approved allocations. Subtract this
  from certified value for available capacity. Submitted claims appear in
  the review queue and do not reserve capacity.
* Gross posted value includes every posted managed invoice generation.
  Posted supplier credits reduce this to net billing. Subtract net billing
  from protected or certified value for the corresponding gap. A credit
  changes neither certified work nor an approved reservation.
* Open blockers count persistent open blocking findings. Several may concern
  one claim. Review each finding and revalidate the source document. Amounts
  on findings may overlap. A red reconciliation warning opens the affected
  packages. Investigate those records before relying on totals.

Click a metric or an analysis row to inspect the source records. Review
queues show up to five documents each and the exception preview shows eight.
The queue links open the full lists. Ready to Bill covers initial generation
on active agreements with verified reservations and no open blocker.
Native preflight checks depend on source permissions. The billing workflow
always checks the current configuration, supplier reference and authorizations
again under lock. Cancelled or fully credited generations require the separate
replacement workflow. Use the claim Billing tab to inspect generations and
line-level credit quantities, subject to native accounting access.

Reporting → Subcontract Financial Ledger and Work Package Ledger also
include prepared scope. Check lifecycle before comparing with the dashboard.
Use optional columns and the native Actions → Export command with export
permission. Keep currencies separate. Quantities belong to their individual
units. No unrestricted sum pivot is provided.

## Printing

Use the native Actions menu on a certified measurement, claim, or prepared
agreement. The three reports use the company's external layout and current
permissions. Configure company address, logo and paper settings. Enable the
Odoo PDF engine and ensure the server can reach its report assets. The
tested engine is base_report_wkhtmltox with wkhtmltopdf 0.12.6 patched Qt.
Only certified measurements print as certificates. Claims distinguish the
submitted baseline and approved amounts from current protection. Draft claim
figures are estimates. Ledgers show the current position at generation time.
Accounting references require both native and billing history access.
Printed approval names are audit information. Generated reports are not
cached as public attachments.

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

## Reservation and rounding policy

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
downstream checks. The downstream guard rejects release unless
all historical attempts are cancelled, never posted and carry a cancellation
reason. A credit or a payment never restores claim capacity.

## Production enrollment

Use a confirmed, dedicated service purchase with explicit company ownership.
A service can occur on multiple lines of one order. Use ordered billing, a
compatible purchase journal, a supplier payable account and mapped service
expense accounts. Review the purchase taxes, fiscal position, analytical
distribution and supplier before preparing scope. Existing financial usage,
even cancelled usage, requires separate review outside this clean-start workflow.
There is no conversion or automatic adoption of old invoices.

An administrator with native billing access can attach the activation decision
and select Activate billing on the prepared agreement. Switch to the agreement
company first. Enrollment is permanent, including after hold, closure,
cancellation and archival. Supplier bills must come through approved claims.
A hold stops regular certification, approval and ordinary billing. Historical
credits and evidenced corrections remain subject to the reservation ceiling.
Close requires a reason and resolution of open commitments. Supplier payment
is independent. Cancel unused agreement requires no claims or certificates.

Managed products, purchase lines, claim links, reversal links and recognized
supplier purchase origins are checked in the ORM. A hidden charge recorded
with unrelated products or accounts and no recognizable relationship cannot
reliably be identified. This add-on does not prevent database administrators
or trusted server code from altering the system.

## Billing an approval

Assign Subcontract Accountant separately from native Billing, Purchase and
Project access. Use the Billing page of the approved claim. Enter the actual
supplier invoice reference and attach the invoice. A direct Create Bill call
without a separate reference uses the evidenced claim as the invoice.
Case folding and collapsed whitespace define uniqueness by company,
commercial supplier and document type. Cancelled references remain reserved.

Open the draft from its generation or Billing menu. Review native tax totals,
journal and payment terms before posting. For an incorrect draft, cancel
through the claim with a reason and document. Create a replacement with its
own reference and supporting evidence. Managed drafts use the native purchase
defaults and today's invoice date. Commercial edits, recurring billing,
cash rounding and automatic future scheduling are unsupported. Resolve
configuration errors before posting. Revalidate Billing records blocking
problems against the approval. A rejected transaction leaves no separate
audit entry. Revalidation supersedes previous findings only after another
check. It never grants an override.

Use Create Credit Note for one original line at a time. Supply a positive
quantity in its original unit, an actual credit reference, reason and evidence.
Post or cancel that credit draft before preparing the next one. The native
vendor refund links the original through reversed_entry_id. The workflow does
not invoke automatic cancellation or force payment reconciliation. An invoice
can be replaced only after all commercial lines and native transaction-currency
taxes reverse completely, or following a never-posted cancellation. Use the
current approved quantity and original allocation history. A split that cannot
reconcile in currency precision is refused. Credits require compatible original
tax and account configuration. Resolve changes with Accounting before retrying.
Native Odoo handles exchange rates, payment registration and settlement.

## Financial sources for reporting

- Scope uses contract_amount_untaxed and package contracted_qty, agreed_rate
  and amount_untaxed. Use certified_amount_untaxed and effective_certified_qty
  for certification. Use protected_reserved_amount and protected_allocated_qty
  for reservations, available_certified_amount and available_claim_qty for
  capacity. Include archived documents and corrections.
- pending_claim_count and pending_requested_amount summarize submissions.
  awaiting_billing counts distinct approvals eligible for their first bill.
  Cancelled drafts and fully credited bills require the replacement workflow.
- gt.swol.billing.attempt orders generations by claim and generation.
  Follow bill_id, previous_id and move_ids. Each commercial account.move.line
  links swol_claim_line_id, its allocation_ids, swol_package_id and
  purchase_line_id. Refunds identify swol_source_line_id. Never multiply
  invoice subtotals by joining to every certificate allocation.
- draft_billed, gross_billed, posted_credits and net_billed use native
  commercial line subtotals. Only packages expose draft_qty, gross_qty,
  credited_qty and net_qty. Never aggregate unlike units or currencies.
  certified_gap and protected_gap compare untaxed amounts to net billing.
  Neither measures new claim eligibility. Use blocking_exception_count
  and gt.swol.exception for open issues.
- Ledger readers receive commercial aggregates. Read amount_tax, amount_total,
  payment_state and amount_residual directly from authorized native moves.
  A residual can include tax. Do not infer payment from an untaxed credit.
  Preserve standard accounting ACLs and record rules in every drill-down.

## Transaction discipline

Acquire sorted contract rows first. Preparation and activation then lock the
purchase, packages and applicable dedicated products. Claim operations
lock document headers, packages, generations and moves in that order.
The common contract row serializes modifications within a subcontract.
Native supplier line creation and product changes touch company service
product rows so an old transaction cannot miss an enrollment committed
concurrently. The lock version update preserves write_date. Unrelated
goods and shared products do not require that update. Retry whole transactions
on PostgreSQL serialization errors. No financial business method commits.
