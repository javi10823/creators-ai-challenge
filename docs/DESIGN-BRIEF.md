# Design brief: AI Talent Agent for brand deals

For a visual pass (Claude Design or any designer). **The product already works**: screens, data and states below exist and are wired to a real API. This brief says what each screen must communicate. Visual style: clean, sober, warm; not a SaaS dashboard cliché. Keep the structure; improve hierarchy, spacing, typography, colour and polish.

## Who uses it
A **non-technical founder** opens a link, plays a *brand* talking to a content creator's AI manager, then switches to the *creator's* side to decide what the agent could not. He must understand every screen without explanation. Reviewers will also try to trick the agent and will open the *Inspector* to see why it did something.

## The one thing the design must make obvious
The agent never commits the creator outside her rules. Whenever something needs the creator, the UI says so plainly and shows **exactly what she would be approving**.

## Screens and what they carry

1. **Sign in**: one form (username, password), a clear error.
2. **Top bar**: product name; three views, *I am the brand* / *I am the creator* / *Inspector*; creator selector (Lucía Ferraro, Tomás Ibarra); sign out. The brand/creator switch must be impossible to miss.
3. **Brand view** (three columns on desktop, stacked on phone):
   - *Conversations*: "New conversation" button; list with brand name, last message, status badge (closed, declined, spam, awaiting brand, awaiting creator, negotiating).
   - *New conversation form*: creator context (handle, vertical, audience), brand name, first message.
   - *Chat*: bubbles (brand right, agent left), timestamps, an **offer card inside the agent's message** (deliverables, content fee, usage, exclusivity, payment, go-live date, total, "what the fee includes" disclosure), italic "holding" messages when the creator is deciding, a **"thinking" indicator that names the current step** ("Pricing the scope", "Double-checking the reply"), the reply appearing sentence by sentence, a green "Deal closed at $X · 2.06× your first offer" bar, composer.
   - *Deal sheet* (side panel, live): status and what happens next in one sentence; "What you asked for" card; "Our current offer" card; agreement summary when closed.
4. **Creator view**, tabs:
   - **Needs your decision** (badge with count): per request: brand, type (needs approval / after the close), the brand's own words quoted, *why the agent is asking* (bullets), *its recommendation*, an offer card titled "What I would offer if you approve", and three actions: **Approve exactly this**, **Decline**, **Tell it how to proceed** (free text, then a card "This is exactly what you would approve" and "Confirm and approve"). After-the-close requests have a text box: "Your reply to the brand (sent as written)".
   - **Inbox**: grouped *Needs you* / *In progress* / *Done*; each row: brand, status, why it is where it is ("Real offer · est. $1,650 · waiting on the brand"), last message, brand offer and our offer; *Filtered out (n)* collapsed section for spam and declined-by-rule, each with its reason.
   - **Closed deals**: three figures (deals closed, overall uplift on comparable deals, closed vs first offers) and a list "Offer $800 → closed $1,650 · 2.06×" with a note when the scope grew and the deal is not counted in the multiple.
   - **Rates, rules & voice**: editable voice; rate card table (list price, floor, needs my approval); usage and exclusivity (% per 30 days, maximum days); payment term, minimum lead time, bundle discount, gifting; blocked categories and "ask me first" categories as removable tags; content languages; notes; sticky save bar with *Save changes / Revert* and plain-language validation ("the floor cannot be higher than the list price"); confirmation that explains versions.
5. **Inspector** (internal, shows floors and rules): KPI strip (conversations, deals, asked the creator, commits refused by the rules, drafts blocked by the guard, safe-template fallbacks, model calls, tokens, average step time); conversation list; a **timeline per run** with a coloured kind badge (node, model call, tool, decision, guard, commit), name, duration, tokens, model; each step expands to its JSON; failures stand out.

## States every data view needs
Loading (skeleton), error (message + retry), empty (a sentence that says what will appear and when), plus: disabled actions while the agent is working, form validation, "agent not configured" notice.

## Tone of the copy
Plain English, no jargon. The creator is addressed as "you"; the brand is told what comes next. Never expose the creator's floor or internal rules on the brand side.

## Constraints
React 18 + TypeScript, plain CSS variables (see `frontend/src/index.css`), mobile-first widths down to 360 px, WCAG AA contrast, visible focus, reduced-motion respected. Money is always text with two decimals.
