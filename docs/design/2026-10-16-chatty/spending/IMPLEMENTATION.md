# Spending UI implementation

The selected D concept extends Chatty's paper notebook identity with a restrained ledger: three quiet totals, sage scope controls, ruled call rows, and folded receipts. Existing portraits, icons, Roboto type, and conversation layout remain canonical. The ledger total uses the local serif stack. The paper and sprig assets are optimized local WebP files.

## Behavior

- Conversation, current character lifetime, and app lifetime totals open the matching Spending view.
- Reply stamps unfold actual token and cost parts. Unknown and partial reporting remain explicit. Paid history remains visible in demo mode.
- One live usage subscription refreshes global and matching session metadata, including background calls. It never restores messages or drafts from the metadata refresh.
- Character inspection does not switch the active chat. Work/model filters and CSV export use identical server filters.
- Older pages remain stable during live activity, including while a page is still loading. Refresh calls returns to the latest page. A failed request retries its original cursor.
- New conversation, persona changes, and idle rollover clear transient reply costs. Detached turn receipts cannot replace the active conversation totals.

## Verification

Frontend regression coverage includes paid/demo/unknown/partial formatting, live refresh, session scoping, turn races, filters, CSV URLs, pagination, failed refresh retry, and live activity while an older page loads. The focused independent review identified three refresh/pagination issues; all were reproduced, fixed, and reviewed again without remaining material findings.

Browser checks used an isolated fake-provider data directory. Desktop widths 1280 and 1440 and a 390 × 844 mobile viewport were inspected. Receipts fit without horizontal overflow; the composer stays reachable. Character inspection, empty filters, live updates, and receipt expansion worked. Escape preserved an unsent draft and returned focus to the opening total. The final browser error/warning log was empty.

Real hosted-model billing and physical-device keyboard behavior were not tested. Paid and incomplete costs were checked with fixtures; browser screenshots show free demo calls.

## Design tooling closeout

The selected design export and implementation plan were reused; no further paid conversion was requested. Automated URL alignment could not settle because the app intentionally keeps a live EventSource connection open. An image-based alignment request was rejected by automatic approval review because the screenshot included chat content and an unsent draft. That request was not retried or bypassed. Final visual checks and screenshots stayed local.
