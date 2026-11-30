# Boss rules checklist, Hyperliquid Completion (built 30 Oct 2026)
Sources: [M] silo memory, [T] transcript Boss messages (63 found, 29 Oct 09:02Z to 30 Oct 11:47Z, all read), [B] WORKER_BRIEF, [CC] COMPLETION_CONTRACT, [SC] SIMPLIFICATION_CHARTER. Newest dated rule wins. CONFLICT lines show both.

## Closes and trading invariants
- A leader close always gets a follower close. Never blocked by caps, margin, liquidity filter, cooldown, tolerance or CLO. 28 Oct 13:47Z [M]: "No close should ever be blocked."
- A close beats an entry. 28 Oct 13:54Z [M]: "one single missed close can f*** the entire job."
- A pure close needs no extra margin. Split: reduce-only part first, remainder as entry. 28 Oct 13:47Z [M].
- A refused close rests at leader price, stays red until flat. Leader flat and we not flat: queue a close (orphan guard). 28 Oct [M].
- Closes are not reduce-only except where the exchange requires it or the size cannot be worked out. A close sends the fill-proven owned size, not clamped to the exchange net (Boss 18 Nov 13:10Z: "WE COPY THE LEADER"). Unreadable net: re-read once, then send the owned size, not reduce-only (risk accepted 18 Nov 12:06Z). Readable flat net: send nothing. No ownership record: send nothing and alert. A held close is re-sent by the owed-close queue once ownership appears. Never set by intent.
- User-owned coins are traded too: if the leader trades it, we trade it. 28 Oct 14:31Z [T]: "USER-OWNED COINS ARE NOT OFF-LIMITS." CONFLICT: 24 Oct 20:07 UK [M] said user items are never RED and never adopted or closed. Newer 28 Oct wins for trading; never adopt or close Boss's sleeve still stands.
- Wallet cap: max 10 followed wallets (websockets). An 11th websocket wallet is rejected loudly. Wallets beyond ten run on polling (Boss 18 Nov; supersedes "exit-only beyond ten" of 28 Oct). Retired wallets are labelled "exiting" while holding positions, then leave the roster. 28 Oct 09:11Z [T]: "the cap is ten wallets due to the web sockets." Never propose raising it.
- Liquidity filter: skip low-volume assets before send (ILLIQUID_SKIP). Never blocks closes or reductions. 24 Oct 17:44 UK [M]: "we should stay clear of assets with low volume altogether." CONFLICT: 9 Oct [M] said "we trade every market the leader trades." Newer 24 Oct wins. Threshold 3000 USD 24h (verify).
- Scope: every perp the leader trades, except spot. A skip needs a Boss-approved rule or a coin missing on the follower network, with a named reason. 25 Oct 11:00 UK [B].
- Entry price: fresh follower mid no older than 5 s, else no order. Default slippage 0.2%. 9 Oct 13:26Z [M]: "0.2 yes fresh price."
- Missed entry: take if same/better or within tolerance; else rest a limit at leader price and show a diff. No clock expiry. ENG-017 [M] (verify date).
- Netting: opposite leaders net like the exchange, per-leader attribution on screen. Never skip opposite entries. 9 Oct 15:46:42 [M]: "Let them net."
- Mainnet liquidation must be parity or better: ours further from mark than the leader's, or skip. 21 Oct 12:36Z [M]; 30 Oct 11:41Z [T]: "it must be parity or better" (verify which item).
- Close flip: send as the leader sized. If the engine owns no other sleeve on that asset, close the whole asset position. 30 Oct 11:41Z [T].
- Dust: no engine dust left when the asset goes flat on the exchange. 29 Oct 16:10Z [T]: "as long as when the asset goes flat on the exchange there is no dust leftover that is all that matters."
- Speed: detection to exchange reply 2 s or less; long tail is a defect. [B] invariant E (verify date).
- Replay: every leader fill ends as copied, replayed, limit plus diff, or a named skip. Idempotent. UNRESOLVED must be 0. [B] A and B (verify date).
- 429 rate limits never pause entries or flip wallet modes. Watchdogs only alert. [B] D (verify date).
- Mainnet only on Boss's word. Mainnet leftovers are not ours to trade or close. [M].

## Workflow and who does what
- Builder = hermes:engineering-controller. Only the link to the DeepSeek sub-agents; never edits files. Each DeepSeek worker edits one file per task; builder checks git diff and re-runs tests. 30 Oct 11:13Z [T]: "The builder does not do the file edits itself." CONFLICT: 30 Oct 03:50Z [M] said builder edits files. Newer 11:13Z wins.
- Hermes is two roles. Builder above; engineer = hermes:systems-engineer, separate session (inbox issue 12). Engineer is sole writer of the four router files. Rescues and monitors; takes no build work. 30 Oct 00:22Z [T]: "let's refer to the two Hermes in futures as engineer and builder." Role detail [M] (verify).
- GPT panes: nine CC1 panes (Coda #1, Reviewer #9, Matrix #10, Invo #11, Coda2 #13, Reviewer2 #14, UI #15, Tests-A #16, Tests-B #17), all visible, tiled, no focus steal, CDP 9225. 30 Oct 01:13Z [T]: "All GPT visible no focus steal."
- Controller tasks GPT panes directly; Reviewer PASS or SEND-BACK gates; only PASSED SHAs reach the controller. Builder wires panes and rescues stuck ones. 29 Oct 21:14Z and 21:16Z [T].
- Maximum concurrency on every lane (GPT panes and builder's workers). 29 Oct 21:47Z [T]; 30 Oct 11:19Z [T]: "all lanes are operating at concurrency."
- Adversarial review by a lane that did not write the work, before anything reaches the controller. Raw run output and IDENTITY line required. 24 Oct 09:21 UK [M]; 29 Oct 21:09Z [T].
- Codex: non-engine work only, reports on the Claude inbox (issue 5). Rescue route if builder goes down, non-engine only. 28 Oct 02:38Z [M]: "Codex is OFF engine work for good." CONFLICT: 27 Oct 20:22Z [M] gave Codex engine ops. Newer 28 Oct wins.
- Testnet work is pre-authorised; controller orders are Boss's standing orders. No approval gates. 24 Oct 10:05 UK [M]: "don't create hurdles for yourself."
- Testnet restarts, flatten, cancel-all, state reset are allowed and expected. Never add "don't flatten" caveats. 24 Oct 15:09 UK [M]: "it's fucking testnet, it's risk free."
- Every fix is a hot fix: swap build on the same state, gap under 20 s, agent attached until replay catches up. Only one final zeroed restart remains, then none until mainnet go-live. 27 Oct 12:12Z [M]; 26 Oct 23:40Z [M].
- Engine and UI restart as one pair with one identity block. 25 Oct 22:29 UK [M].
- Repo stays spotless. Running folders read-only. ops/BUILD_IDENTITY.md is the one identity page. 24 Oct 10:31 UK [M].
- Every order cites contract IDs (CC-1, CHARTER-1, record IDs). Graphify refreshed at each gate; controller reads GRAPH_REPORT.md. 29 Oct 21:39Z [T]; [CC] sections 2 and 4.
- Keep the two-month-old engine version; archive with tags, delete no branches. 25 Oct 12:46 UK [M].
- Worker posts start with their name (CODEX: or HERMES:). Brief undated (verify).

## Credits and paid models
- No Luna workers until Boss says otherwise. 30 Oct 10:12Z [T]: "He is not to use Luna until further notice." CONFLICT: 29 Oct 20:56Z [T] allowed up to four Luna workers. Newer 30 Oct wins.
- Codex is paid: Luna only, never free models or model switches. Free models are for Hermes sub-agents only. 25 Oct 21:29 UK [M]: "Codex cannot use free models, he is a paid service, but he's only allowed to use Luna."
- DeepSeek proxy (:9655): max 3 concurrent channels across all functions combined. 22 Oct 19:33 UK [M]. 30 Oct 12:04Z [T]: the 3 channels are RESERVED for the build workers; no helper/aux model, no other session may use the proxy. Helpers on a paid or no-credit route go to a free non-proxy route (free OpenRouter or Nous), else report to Boss.
- Never open new Hermes or pane sessions. Keep transcripts short. 30 Oct 09:12Z [M] (Hermes 402, no credits, caused the stall).
- Kanban stays OFF. ESTOP files stay; never delete them. Failing tasks are reported, never re-queued; retries cap at 2. 29 Oct 22:00Z [T]; 22:03Z [T].
- Low-credit mode: do not ask Boss what workers can answer; short numbered orders. 27 Oct 20:38Z [M].
- Haiku only for mechanical reads and checks. Judgement stays with the controller. 29 Oct 01:58Z [M]; 22:29Z [T]: "use haiku wherever possible."
- No Claude builder subagents for code or review. No Claude sessions on the PC unless Boss says go that moment. 23 Oct 00:19 UK and 08:08 UK [M].
- No pollers, watchers or loops on the PC without express consent. Only approved poll: Hermes 10-minute cron (29 Oct 20:11Z [M]). Controller cloud timers allowed (verify half-hourly timer, 30 Oct 00:57Z [T]).
- No aggressive polling of the OpenAI or ChatGPT API or panes. 29 Oct 22:31Z [T]: "make sure nothing is aggressively polling the open AI API."

## Alerts and Telegram
- Every Boss-only decision gets a Telegram ping via the builder the moment it opens. 30 Oct 11:42Z [M]: "he had to remind me twice."
- Send URGENT-TELEGRAM to hermes:engineering-controller (the builder): one plain-English sentence plus your recommendation.
- Also ping at once for a missed close, engine down, swap start, swap end. 29 Oct 02:00Z [M].
- Any question for Boss, on any channel, goes via the Telegram route. 29 Oct 22:03Z [T]: "get Hermes to send me a message on telegram." Boss also allowed the token; controller decision: never hold the token (verify).
- Before posting a decision for Boss, check memory for his answer. Do not re-ask answered decisions. 30 Oct 11:42Z [M].
- Decision cards only for goal-changing choices. 27 Oct 20:38Z [M].

## Communication style
- Plain short English. Own mistakes. Verify before claiming. [M] (undated, verify).
- Status at least hourly, UK time, with the IDENTITY line. 28 Oct [M]; hourly wake 29 Oct 22:27Z [T] (verify).
- Never ask Boss what is already answered. 30 Oct 11:45Z [T]: "why are you repeatedly saying that you agree and then promptly forgetting them."
- Never ask Boss technical or status questions. Replies are results or decisions only he can make. 15 Oct 06:13Z [M]; 30 Oct 11:41Z [T]: "What a preposterous question."
- Share decisions with all threads. 30 Oct 11:47Z [T]: "make sure it is shared with all threads."
- Never write "external agent" or "Boss's agent". 20 Oct 05:39Z [M].
- Keep a written plan that survives context breaks. 29 Oct 21:26Z [T]: "it will not be lost."

## Engine design rules
- No patching around faults: a fault is a loud error to root-cause, never a fallback trading on guessed state. 30 Oct 11:43Z [T]: "you are circumventing the true issue."
- A setting that exists is readable. Design no behaviour for "unreadable". 30 Oct 11:41Z [T]: "If the setting is set then it exists." Settled 30 Oct 11:44Z: no policy for an unreadable setting; the silent fallbacks in the reader are deleted and a failed read is an ordinary engine fault.
- Ponytail means delete code. Each package reports net lines added and removed; add-only work is sent back. Proof stays small: one close suite, one regression runner, one oracle. 29 Oct 21:26Z [T]; [SC] rules 2 and 4 (verify wording).
- Demolition rule: every gate, veto, state writer and test names the invariant it protects; no invariant means delete. [SC] rule 8 (verify date).
- Soak: 24 hours on testnet before mainnet, zero missed closes, zero lost fills. 30 Oct 11:41Z [T]: "yes I agree with the 24 hour soak." CONFLICT: 15 Oct [M] said 24-48 h. Newer wins.
- Safe close fix first, then simplify. Release candidate by 31 Oct 21:30Z. 29 Oct 21:29Z [T] and 21:26Z [T]: "this shouldn't be finished in 48 hours." [SC] clarifies: 48 h covers the close contract, not every pass.
- Engine base is Build 3 Core (live a1acc28). Build 4 is reference only, not code. 29 Oct 21:45Z [T]: "just learning lessons from it"; [CC] section 1.
- Config persists outside the state folder; zeroing state never zeroes the roster. 25 Oct 22:52 UK [M].

## Boss decisions already made (with date)
- 9 Oct 13:26Z: OD-01 fresh follower mid; OD-10 slippage 0.2%. [M]
- 9 Oct: certification uses real active MAINNET leaders with orders to our TESTNET follower. [M]
- 9 Oct 14:40Z: XYZ (HIP-3) markets absent on testnet; record as "not available", not failures. [M]
- 9 Oct 15:46:42: netting, "Let them net." [M]
- 17 Oct 11:37 UK: testnet restarts, arm and disarm need no approval. [M]
- 21 Oct 12:36Z: strict mainnet liquidation parity. [M]
- 24 Oct 17:44 UK: avoid low-volume assets. [M]
- 25 Oct 12:46 UK: archive only, delete nothing. [M]
- 28 Oct 09:11Z: wallet cap 10, exit-only beyond. [T]
- 28 Oct 13:47Z: closes never blocked. [T]
- 28 Oct 14:31Z: user-owned coins traded; never adopted or closed. [T]
- 29 Oct 16:10Z: dust rule. [T]
- 29 Oct 21:29Z: safe close fix first, then simplify (decision card). [T]
- 29 Oct 22:00Z: kanban stays off. [T]
- 30 Oct 09:12Z: no new Hermes sessions. [M]
- 30 Oct 10:12Z: no Luna until further notice. [T]
- 30 Oct 11:13Z: builder only links to sub-agents. [T]
- 30 Oct 11:41Z: single sender host yes; close flip rule; parity or better; 24 h soak; "agree with everything else." [T]
- Mainnet go, signer switch, caps, loss limit, parity, canary size: Boss only. [CC] section 5.

## Things the controller got wrong and must not repeat
- Restated invariants as news and wrote its own A-H list. Read the repo contract first. 25 Oct 11:03 UK [M].
- Accepted worker verdicts without testing against invariants. 24 Oct 20:21 UK [M].
- Called orders on user-owned coins a breach. 28 Oct 14:31Z [M].
- Proposed raising the wallet cap above 10. 28 Oct 09:11Z [T].
- Labelled fixes "queued for the restart". 27 Oct 11:31Z [M].
- Spawned Claude builder subagents for code. 23 Oct 00:19 UK [M].
- Started PC Claude sessions and called it delegation. 23 Oct 08:08 UK [M].
- Told Codex it could use free models. 25 Oct 21:29 UK [M].
- Left Boss-only decisions open with no Telegram ping. 30 Oct 11:42Z [M].
- Re-asked an answered decision and framed a fault as a question. 30 Oct 11:41-11:43Z [T].
- Designed fallbacks for an unreadable state. 30 Oct 11:43Z [T].
- Used "hot fix" and "restart" interchangeably. 26 Oct 23:40Z [M].
- Waited on events with no timer for 4h47m. 29 Oct 15:54Z [M].
- Relied on issue comments to wake the controller; only PR and router surfaces wake it. 24 Oct 11:39 UK [M].
- Half-hourly wake burned credits but never pinged the builder; lanes under-used. 30 Oct 10:10Z and 11:19Z [T].
- Said "agree" then forgot the agreed rules. 30 Oct 11:45Z [T].
- Let proof gates and layers grow larger than the engine. 29 Oct 21:22Z [T].
