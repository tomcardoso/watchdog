# Models, cost and settings

Watchdog uses an AI model at three steps: to classify each document, to extract its facts, and, once per batch, for the finishing steps (matching entities, flagging contradictions, writing summaries, the timeline and the briefing). This page explains how Watchdog reaches those models, which ones it uses, what a run costs and how to control it. The second half is a reference for every field on the **Settings** screen.

The defaults are sensible, and most people only ever change a few of these.

## Claude: subscription or API key

Watchdog is built around Claude and uses it by default. It can reach Claude in two ways:

- **API key.** A key from the [Anthropic Console](https://console.anthropic.com), billed per token (the units models read and write, roughly three-quarters of a word each) to your Anthropic account.
- **Claude subscription.** Your Claude [Pro or Max plan](https://claude.com/pricing), signed in through your browser. It is not metered, but it has a usage limit.

**Settings → Models & keys** has three parts: **Models** chooses the model for each step of adding documents, **Keys** is where keys are added, named and given a spending limit, and **Paid with** chooses what pays.

**Paid with** has a line for each kind of work:

- **Adding documents**: one line per provider your steps use, naming the steps it pays for. A line for Claude offers your Claude subscription or any of your Anthropic keys; a line for another provider offers that provider's keys, and shows the key as plain text when you have only one. We recommend an **API key** for Claude here. With the default model it costs roughly US$1 per 1,000 pages, and it has no usage limit to run into.
- **Ask Claude and Research**: questions and web research, which always run on Claude. Choose your Claude subscription or an Anthropic key; it can be a different key from the one adding documents uses. We recommend your **subscription** here, if you have one: a conversation costs nothing extra on it unless your Claude account has extra usage turned on, and its limit is rarely a problem for questions. First check whether your account lets Anthropic [train on what you send](#what-each-provider-may-do-with-your-text).

**Add a key…** in any menu takes you to **Keys**, with the form for that provider open. An investigation can bill a different key from its Overview. Until you choose, adding your first Anthropic key sets Claude to use it, and Ask Claude follows the steps' choice until you set it on its own.

You can also put both on one or the other. A subscription alone suits trying Watchdog and small investigations. Its usage limit is shared with the rest of your Claude use, and a batch of large documents can reach it. When it does, the run stops and keeps every document it finished; switch on **Wait out rate limits** in the Add documents options to have it wait and carry on instead. A Max plan raises the limit.

A run set to use your subscription runs on it or not at all. Before each call, Watchdog checks that Claude Code (the program Watchdog uses to reach Claude on a subscription) is signed in with your Claude account. If it is signed in with an Anthropic Console account, a sign-in token or an API key instead, or a setting on this computer would send calls somewhere else, the call stops before it runs: each of those is billed to another account, per token. Sign in again with your Claude account under **Settings → Models & keys**. If your subscription's limit is reached and Claude Code reports that [extra usage](https://support.claude.com/en/articles/12429409-manage-usage-credits-for-paid-claude-plans) (paid for at API rates) is now covering calls, the run stops as well. In both cases the documents it has not finished stay queued. **Ask Claude** and **Web research** are held to the same rule: the conversation stops, and you start a new one once the problem is fixed or the limit resets. Claude Code says extra usage is paying only once a paid call has been accepted, so the calls already running at that moment may be charged for: up to three with the subscription's default of three documents at once, plus any Ask Claude turn under way; **Activity → Usage** lists each one, with its step, document and time, so you can match it against your Claude account. To be sure nothing is charged, also turn off extra usage in your Claude account's settings; Watchdog cannot turn it off for you. After a stop like that, Watchdog won't use your subscription in that investigation again until you open **Activity → Usage** and choose **I've checked this**, so a new run can't be charged the same way without you knowing.

If you would rather finish a batch on extra usage than wait for your limit to reset, turn on **Allow extra usage** under **Settings → Claude subscription**. Runs and conversations then carry on past the limit, and extra usage pays for them at API rates. **Activity → Usage** marks those calls as charged, with the cost Claude Code reported, and in a processing run they count towards the investigation's [spending limit](#a-spending-limit-for-one-investigation). Your Claude account's own cap on extra usage still applies. While it is on, **Auto-approve** no longer skips the public-records pause, since the run may be charged.

**Ask Claude** and **Web research** always run on Claude, so they need a Claude sign-in or key whatever the other steps use.

## Choosing models

Each step has its own model, chosen in the **Models** table at the top of **Settings → Models & keys**: classifying, extracting, and the finishing step's housekeeping (matching, contradictions, the timeline, dates) and writing (entity summaries, the briefing). All of them default to Claude Haiku 5.5, Claude's fast, inexpensive model, with extraction set to think hard (the `high` effort level). In Watchdog's own testing, that combination found as many of the items that matter most as any other setting, at a fraction of the cost (see [How the defaults were chosen](#how-the-defaults-were-chosen)).

**Effort** sets how much a model thinks before it answers. Thinking is billed as output, so extractor effort is the biggest cost lever after the model itself. Lower it to `medium` or `low` to cut cost, at some loss of what is found; `xhigh` and `max` go further for the hardest documents, on the models that support them.

The main alternatives for extraction:

- **Claude Sonnet 5.6** (`sonnet`). At `high` effort it found somewhat more of a document's main facts than Haiku in testing, and no more of the items that matter most, at about ten times the cost. It was also faster. A reasonable choice for a small batch, or when speed matters. At `medium` it did no better than Haiku at `high`.
- **OpenAI's GPT-6 Luna** (`openai:gpt-6-luna`) at `medium` effort. About a fifth of Haiku's cost per page, and it found less than Haiku at `high`. It needs an OpenAI key.

The finishing steps have two rows of their own. In testing, Claude Sonnet 5.6 on the **writing** row gave clearer entity summaries and briefings than Haiku, at about US$0.40 instead of US$0.02 for six documents of 209 pages. That is the one to raise if a briefing reads thin. On the **housekeeping** row it matched duplicates no better and found no more conflicts between documents, at about 20 times the cost.

### Using GPT-6 Luna

1. Go to [platform.openai.com](https://platform.openai.com), sign in or create an account, and open **API keys**.
2. Add a payment method under **Settings → Billing**. OpenAI's API has no free tier, so a card must be on file before a key can make paid calls.
3. Create a secret key and copy it. It is shown only once.
4. In Watchdog, open **Settings → Models & keys** and add the key under OpenAI. In the **Models** table above it, set **Extract** to GPT-6 Luna; then, under **Settings → Model options**, set Extractor effort to `medium`.

## Other providers

Any step except Ask Claude and Web research can run on another provider, with that provider's own key. Watchdog favours none of them.

When you add your first key for a provider, any step still on its default that has no way to run (for example, a fresh install with no Claude sign-in or Anthropic key) switches to that provider's recommended model: GPT-6 Luna for OpenAI, Gemini Helium for Google Gemini, DeepSeek Flash for DeepSeek, Claude Haiku 5.5 for Anthropic. A step you chose yourself is never changed, and the app says when it moved one. A model field takes a Claude tier (`haiku` or `sonnet`, reached through your Claude billing mode) or a `provider:model` value. The picker lists each provider's current models, grouped by provider with their prices; you can also type a value and press Enter.

| Value | Runs on |
|---|---|
| `haiku` | Claude Haiku 5.5, the default for every step. US$0.10 in and US$0.50 out per million tokens for requests up to 100,000 tokens, five times that for a longer one ([long prompts](#long-prompts)). |
| `sonnet` | Claude Sonnet 5.6: US$2 in and US$10 out per million tokens. |
| `haiku-5.5` / `sonnet-5.6` | The same models by version. |
| `openai:gpt-6-luna` | GPT-6 Luna, OpenAI's high-volume model: US$0.10 in, US$0.50 out. |
| `openai:gpt-6.1-terra` | GPT-6.1 Terra, OpenAI's mid-range model: US$1 in, US$5 out. |
| `gemini:gemini-helium` | Gemini Helium: US$1.50 in and US$7.50 out ([Google's prices](https://ai.google.dev/gemini-api/docs/pricing)). `gemini:gemini-3.5-flash-lite` is Google's cheapest current model, at US$0.30 in and US$2.50 out. |
| `deepseek:deepseek-flash` | DeepSeek V4.1 Flash. `deepseek:deepseek-v4-pro` is DeepSeek V4 Pro. Append `-thinking` to either for thinking mode. Rates double during DeepSeek's peak hours (below). |
| `openrouter:<vendor>/<model>` | [OpenRouter](https://openrouter.ai): one key that routes to many hosted models, named as [OpenRouter lists them](https://openrouter.ai/models). |
| `local:<model>` | A model on your own computer or network; see [Local and self-hosted models](#local-and-self-hosted-models). |

Watchdog lists only models at about the level of Claude's Haiku and Sonnet. Each provider's larger models are left out: they are built for harder work than any step here, and most cost more than Sonnet. When a provider replaces a model with a newer one at the same level, an update to Watchdog moves to it, and a setting that named the old model changes to the new one. Other providers' models have been measured only on Watchdog's small test set, so the defaults stay on Claude and nothing goes elsewhere unless you choose it.

Effort levels vary by model. Every current Claude and OpenAI model takes all five, from `low` to `max`. Gemini takes `low`, `medium` and `high`, and Gemini Helium also `xhigh`. DeepSeek takes `low`, `high` and `max`, and only in thinking mode. If you ask a model for a level it doesn't support, the run stops with an error instead of quietly using another level.

**DeepSeek charges by the clock.** Every rate doubles during its [peak hours](https://api-docs.deepseek.com/quick_start/pricing), 01:00 to 04:00 and 06:00 to 10:00 UTC (21:00 to 00:00 and 02:00 to 06:00 Eastern), Monday to Friday. A daytime run in North America is off-peak; an overnight weekday batch may not be. Watchdog prices each call at the rate in force when it is made.

### What each provider may do with your text

Watchdog shows a line about this wherever you add a key or sign in. This is what each provider's own pages said on December 24, 2026; they change, so follow the link before you rely on one.

| Provider | Used to train or improve its models? | Kept for |
|---|---|---|
| Claude, on a Pro or Max plan ([source](https://code.claude.com/docs/en/data-usage)) | Yes, if the setting in your Claude account is on; you can [turn it off](https://claude.ai/settings/data-privacy-controls) | Five years with the setting on, 30 days with it off |
| Claude, on an API key ([source](https://code.claude.com/docs/en/data-usage)) | No, unless you sign up to share it | 30 days, normally |
| OpenAI ([source](https://developers.openai.com/api/docs/guides/your-data)) | No, unless you choose to share it | Up to 30 days, normally, to check for abuse |
| Google Gemini, on a project with billing turned on ([source](https://ai.google.dev/gemini-api/terms)) | No | "A limited period" |
| Google Gemini, without billing ([source](https://ai.google.dev/gemini-api/terms)) | Yes, and people may read it. Google says not to submit sensitive, confidential or personal information | Not stated |
| DeepSeek ([source](https://cdn.deepseek.com/policies/en-US/deepseek-privacy-policy.html)) | Its privacy policy allows it, unless you ask it not to. It does not say clearly how that applies to a key | See the policy; stored in China |
| OpenRouter ([source](https://openrouter.ai/docs/guides/privacy/provider-logging)) | Depends on the company it passes your text to; you can refuse those that train on it in your OpenRouter account | The same |

A Claude plan is the one route where a setting you may never have looked at decides this, and it is the one we suggest for questions. Check the setting before you start.

## Local and self-hosted models

A model on your own computer or network costs nothing per page, and the text of your documents is not sent to a provider while they are read.

**It does not make Watchdog safe for confidential material.** **Ask Claude** and **Web research** always run on Claude, so a question about an investigation sends text from it to Anthropic, whichever model read the documents. The [public-records rule](getting-started.md) is the same with a local model.

`local` works with any server that speaks the OpenAI-compatible format: [Ollama](https://ollama.com), [LM Studio](https://lmstudio.ai), [llama.cpp](https://github.com/ggml-org/llama.cpp)'s server, [vLLM](https://github.com/vllm-project/vllm) and others. Set **Local model URL** (for example `http://localhost:11434/v1`, Ollama's default), choose a model such as `local:llama-3.3-70b` for a step, and set **Local context window** to the model's real figure, since Watchdog cannot work it out (left unset, it assumes a conservative 8,000 tokens). Most local servers need no key.

When every step of a run uses `local` and the address is on this computer (`localhost`, `127.0.0.1`), Watchdog skips the public-records pause, since nothing goes to anyone else's server. The first time you use Ask Claude or Web research in an investigation read only by a local model, it asks before sending anything to Anthropic. A server at any other address, even on your own network, is another computer, so the pause still appears. Watchdog cannot see what your server does with the text.

**A caveat:** the pipeline demands strictly structured answers, which is the hardest thing to get reliably from a small local model. When it goes wrong, the run doesn't crash; the extraction just comes back thinner, which is easy to miss. Local models have not been through Watchdog's benchmark. Try the classifier and finishing steps locally first, and be sceptical of a local extractor on dense legal or financial material. Usage shows a local call's cost as $0, with a note that it spent time instead.

## Your keys

**Settings → Models & keys** holds a key for each provider (Claude, OpenAI, DeepSeek, Google Gemini, OpenRouter and Local model), shown masked, under **Keys**. **Paid with**, below them, chooses which key pays for what.

When you save a key, Watchdog asks the provider whether it works, with a request that costs nothing, and does not save one the provider refuses. If the provider cannot be asked (you are offline, a firewall is in the way, or the model runs on your own server), the key is saved and Watchdog says it was not checked.

Keys are kept in a file in Watchdog's settings folder, `credentials.json`, which only your user account can read, and each key is encrypted with your computer's secure storage: your login Keychain on a Mac, Windows' data protection, or your desktop's keyring on Linux. A key encrypted on one computer cannot be read on another; replace it there. On a Linux computer with no keyring, keys stay unencrypted in the private file, and the screen warns you.

**Use a key made for Watchdog, with a spending limit.** Create a separate key for Watchdog with each provider, and give its account or project a monthly limit, so a mistake or a stolen key cannot run up an open-ended bill. In Anthropic's Claude Console, set a monthly spend limit under Settings → Billing, or put the key in its own workspace with its own limit. In OpenAI's platform, create a project for Watchdog with its own key and a hard spend limit; spend alerts only send an email. (Checked against the providers' documentation in October 2026.)

### More than one key, and billing

You can keep several named keys for one provider, to bill different accounts: a personal OpenAI key and one your newsroom pays for. **Keys** lists only the providers you have added a key for: **Add a key** at the top adds one for a new provider, and **Add key** beside a provider adds another for it, with a short name. Every key has its own line, showing what it pays for (for example **Pays for adding documents** or **Pays for Ask Claude**, or **Not used**) and whether it is encrypted; the **⋯** menu beside a key renames it, sets its spending limit, replaces it or deletes it. The first key you add for a provider pays for its steps until you choose another under **Paid with**.

<a id="billing"></a>With more than one key for a provider, a **Billing** card on each investigation's Overview chooses which one pays for that investigation's model calls, including Ask Claude when Claude is on an API key. Only the key's name is saved, inside the investigation's folder, so it travels with the folder; on another computer Watchdog uses that computer's key of the same name. If there is none, Watchdog stops before sending anything rather than bill another account. **Activity → Usage** shows the cost per key.

Watchdog uses only the keys you add here. Keys and other model settings in your computer's environment (for example `ANTHROPIC_API_KEY`, which some other software asks you to set) are ignored: the app does not pass them to any of the programs it runs, so they can never decide which account pays.

## Controlling cost

Everything mechanical runs on your computer and costs nothing: OCR, conversion, search, the lead sweep and the watchlist scan. The model is called only for classifying, extracting and the finishing steps, and each document loads only the one record skill that matches it.

**Get a number first.** Once your files are read, the Add documents dialog shows what the run is likely to cost before it asks you to confirm, and nothing is sent until you do. To weigh one model against another, choose **Back**, then **Compare all models**; **Estimate cost** beside it splits the figure into extraction and post-processing. On a metered key the cost is a dollar range. Once the investigation has finished runs, both parts are priced from what those runs really cost. Before that, they are priced at what the same model cost in your other investigations, if you have used it on this computer and Telemetry is on. Failing that, they are priced at the models' list prices and the estimate says so; that figure assumes no caching discount, so treat it as a likely ceiling. Post-processing is the less certain part: its size depends on how much the new documents overlap with what the investigation already holds, which cannot be known until they are read. When an investigation already holds documents but has no finished run to measure that from, the estimate says post-processing may cost more than shown. On a subscription there is no dollar figure: the run is included in your plan and counts towards its usage limit. Each run keeps the estimate it started on beside its recorded cost, so the two can be compared later. Below the cost, the estimate gives a time range for extracting and writing up the batch, taken from earlier runs with the same model on this computer: this investigation's own, or failing those, your other investigations' (with Telemetry on). It scales their pace per document to the batch, so it is a guide rather than a promise: writing up takes longer as the investigation grows, and the documents at once, the provider's rate limits and the documents' length all change the pace. Until a run with that model has been timed there is no time estimate.

The main levers, roughly in order of effect:

- **The extractor's model and effort.** See [Choosing models](#choosing-models). Thinking is billed as output, so effort matters on every model that thinks.
- **Batch mode,** for large dumps. A batch extractor model (`claude-batch:haiku`, or `openai-batch:gpt-6-luna`) submits every extraction as one bulk job at half price. A batch usually finishes within an hour but can take up to 24, so the run submits it and ends; run **Processing** again later (the Overview shows when documents are waiting) to collect the results. You can change the extraction model in the meantime: the next run still checks the batch, with the key of the provider that holds it, and does not send its documents again. If the batch cannot be checked, for instance because that key was removed, its documents wait, and the run says why. Providers keep a batch's results for about a month; after that, its documents are extracted again. Claude batches need an API key. Documents large enough to be split into sections, and the classifier and finishing steps, run normally.
- **The second-read check** (Verify extraction) adds roughly 15 per cent per run on a Claude API key, more on OpenAI. It is off by default.
- **Documents at once** does not change total cost, but lowering it is the fix when a run keeps hitting a rate limit. On a subscription it defaults to 3, since every extraction shares one usage limit. That limit is shared across investigations too: if you add documents to two investigations at once on a subscription, together they extract no more documents at a time than this setting, and the second waits for a free place, saying which investigation it is waiting for. With an API key, each investigation's run uses the full setting.

On a Claude subscription, **Activity → Usage** shows what the work would have cost at published rates. It is marked **Not billed** when Claude Code confirmed that every Claude call used your subscription, and **Extra usage may have been charged** when a call was stopped after extra usage began paying for it. Runs from versions of Watchdog that did not check this are marked **Billing not confirmed** instead: for those, compare the dates with the usage and billing pages of your Anthropic account.

<a id="long-prompts"></a>
### Long prompts cost more on some models

A token is a piece of a word, about four characters of English; it is how providers count and bill text. A few models charge by how long each request's prompt is. On Claude Haiku 5.5, a request whose prompt is over 100,000 tokens is billed entirely at US$0.50 in and US$2.50 out per million, five times the usual rate. On GPT-6 Luna and GPT-6.1 Terra the line is 272,000 tokens, above which input costs twice as much and output one and a half times as much. The prompt counts everything sent, including the part the provider had stored from an earlier request. Gemini, DeepSeek and Claude Sonnet 5.6 cost the same at any length.

On these models Watchdog splits a long document into sections so that every request stays under the line, counting the whole prompt: the document text, the instructions, the record skill, your brief and the list of names and figures sent with it. The one exception is a single page so long that it is over the line on its own, since a page is never cut in two; the processing log notes it. If a request goes over anyway, because the count is an estimate, the processing log notes that too. Such a call is recorded in **Activity → Usage** at the higher rate, as the provider bills it. **Estimate cost** prices it the same way and says how many documents it expects to go over; **Compare all models** notes each model's calls over its own line. Calls recorded by earlier versions were priced at the lower rate; [Bring this investigation up to date](using-watchdog.md#bringing-an-investigation-up-to-date) corrects them.

Watchdog works out each call's cost itself, from the token counts the provider returns and the provider's published prices, because providers do not send a price back. If **Activity → Usage** and your provider's bill disagree, the bill is right.

<a id="spending-limit"></a>
<a id="key-limits"></a>
### A spending limit for a key

Each stored key can have its own spending limit, set from its **⋯** menu in **Settings → Models & keys**. It counts everything that key pays for in Watchdog on this computer, across every investigation and in Ask Claude and Web research, from when you set the limit or last chose **Reset the count**. The key's line shows what it has spent against its limit. Once it is reached, processing stops at its next check, the way an investigation's limit stops it, and Ask Claude refuses a new question on that key; raise the limit, reset the count, or have the investigation bill another key. Calls on your Claude subscription have nothing to count. Work on another computer, or outside Watchdog, isn't counted, so keep a limit with the provider too.

### A spending limit for one conversation

Each Ask Claude conversation can cost at most US$5, and each Web research conversation at most US$10, unless you change the limits under **Settings → Conversations**. The conversation's header shows what it has cost so far against its limit, and what the last answer cost. When a conversation reaches its limit, Watchdog stops it, in the middle of an answer if need be, and refuses further questions in it. To carry on, raise the limit and ask again, or start a new conversation. Set a limit to `0` for none.

The count covers everything the conversation costs, as Claude Code reports it: every answer, any helpers it starts and web search fees. A conversation can pass its limit by a little, since the answer under way finishes the step it is on. On a Claude subscription the limit applies only while **Allow extra usage** is on, since that is the only way a conversation there is charged; it then counts every answer at published rates, whether or not extra usage paid for it. With **Allow extra usage** off, a conversation already stops when extra usage would start paying.

Conversations never count towards an investigation's spending limit, since they can be billed separately, but they do count towards a key's.

### A spending limit for one investigation

The **Spending limit** card on each investigation's Overview stops processing when that investigation has spent a dollar amount you choose. The card shows the limit and what has been recorded so far; choose **Set a limit** (or **Change**), type the amount in US dollars, such as `50`, and press Enter. Leave the field blank for no limit. The limit is saved inside the investigation's folder, so it travels with it.

Both limits apply: a run stops at whichever it reaches first, its investigation's or that of a key it pays with.

Before each document is sent to the model, between the sections of a long document, and before each finishing step, Watchdog adds up what this investigation's processing has already cost, as recorded in **Activity → Usage**, and compares it with the limit. It never uses an estimate. Once the total reaches the limit, the run stops the way it stops at a rate limit: every document that finished is kept, the rest stay queued, a long document keeps the sections it has finished, and a batch waiting to be finished stays waiting. The Add documents dialog says that the limit stopped the run. To carry on, raise the limit or choose **Reset the count**, then add documents again.

A few things to know:

- **It can be passed slightly.** A call already under way when the limit is reached still finishes and is still charged, so the total can end up above the limit by what those calls cost. With several documents being read at once, or several calls of one finishing step sent together, that can be a few documents' worth.
- **What counts.** Classifying, extracting, the finishing steps, **Re-check contradictions** and [bringing an investigation up to date](using-watchdog.md#bringing-an-investigation-up-to-date) count. Ask Claude and Research do not, since they can be billed separately (see [Claude: subscription or API key](#claude-subscription-or-api-key)). Calls on your Claude subscription do not count either: they are not charged per call, so on a subscription the limit has nothing to measure. A batch extraction's cost counts once its results are collected.
- **Reset the count** starts counting again from now. The cost of earlier work stays in **Activity → Usage**; it just no longer counts towards the limit.
- **Estimates are only a warning.** When the estimate in the Add documents dialog is more than is left under the limit, the dialog says so, but the run still asks the public-records question and still starts. It is the recorded cost that stops it.

The limit works alongside a spending limit set with the provider (see [Your keys](#your-keys)), not instead of it: the provider's limit is the one enforced on its side.

## How the defaults were chosen

The defaults come from running a fixed set of real public documents (six filings from a university's insolvency proceeding, 209 pages) through every candidate model and effort level, and checking each result against an answer key. An AI judge that was not one of the models tested read each result blind. **Main facts** are a document's material content; **must not miss** are the items where a miss would cost the story, often a clause in standard wording or a line under a table.

The latest run, in October 2026, briefed every model with the same short investigation brief:

| Model and effort | Main facts | Must not miss | Cost per page | Time per page |
|---|---|---|---|---|
| Claude Haiku 5.5, high | 74% | 72% | $0.0009 | 4.1 s |
| Claude Sonnet 5.5, high | 67% | 65% | $0.0049 | 0.6 s |
| GPT-6 Luna, high | 55% | 44% | $0.0003 | 1.0 s |
| GPT-6 Luna, medium | 52% | 43% | $0.0002 | 0.5 s |
| Claude Sonnet 5.5, medium | 45% | 47% | $0.0035 | 0.4 s |
| Gemini 3.8 Flash, high | 41% | 44% | $0.0028\* | 1.2 s |
| Claude Haiku 5.5, medium | 39% | 39% | $0.0003 | 0.5 s |

\* At Google's promotional price, which ends on 31 December 2026.

A smaller test in December 2026 compared Claude Sonnet 5.6, which replaced Sonnet 5.5, with Haiku, three runs each. The documents were read on a different computer, so compare these figures with each other and not with the table above:

| Model and effort | Main facts | Must not miss | Cost per page |
|---|---|---|---|
| Claude Sonnet 5.6, high | 77–80% | 78–81% | $0.0098 |
| Claude Haiku 5.5, high | 71–74% | 76–81% | $0.0010 |
| Claude Sonnet 5.6, medium | 70–74% | 75–78% | $0.0077 |

Neither test has covered Gemini Helium (which replaced Gemini 3.8 Flash) or GPT-6.1 Terra.

Use these figures to compare models, not as a measure of how much Watchdog will find in your documents: the answer key was drafted by an AI model, from six filings about one institution. Watchdog misses things at any setting, so it gives you facts to check, not a finished read. In the October test every setting ran once, and single runs of one setting have differed by up to three times, so read a gap there as a lead, not a result. DeepSeek, local models and the finishing steps have not been measured in this run. The full results and method are in the repository's [`benchmarks/`](https://github.com/tomcardoso/watchdog/tree/main/benchmarks) folder.

## Settings reference

Open **Settings** from the sidebar (or **Settings…** in the Watchdog menu on a Mac, **File → Settings** on Windows and Linux). Settings apply to every investigation on this computer. Each field shows a one-line description with a **More** link, saves as you change it, and has **Reset to default** when it differs from the default. Its stored name, such as `extractor_model`, is shown beside it in small grey type; everything is stored in `config.json` in Watchdog's settings folder (`.watchdog/` in your home folder).

For one batch only, the **Options** in the Add documents dialog override the processing and model fields without changing them.

Two settings belong to a single investigation and live on its Overview instead: which key pays ([Billing](#billing)) and the [spending limit](#spending-limit).

### Vaults

| Field | Default | What it controls |
|---|---|---|
| Investigations folder | `~/Investigations` | Where each new investigation gets its own folder. Choosing a folder also allows Watchdog to write there. |

### OCR

| Field | Default | What it controls |
|---|---|---|
| OCR engine | `auto` | `auto` uses [Apple Vision](https://developer.apple.com/documentation/vision) on a Mac and [RapidOCR](https://github.com/RapidAI/RapidOCR) elsewhere, which comes with Watchdog. Choose `tesseract` to use [Tesseract](https://github.com/tesseract-ocr/tesseract) instead, if it is installed on the computer with its language data (with [Homebrew](https://brew.sh) on a Mac: `brew install tesseract`). If it isn't installed, documents stop with a message saying so rather than being read by another engine. On our test documents, read on a Mac, Apple Vision misread the fewest words, though on scans it sometimes confused look-alike characters in identifiers (a postal code's `5` read as `S`). RapidOCR read identifiers most accurately (every one on the scans) and misread slightly more words than Apple Vision and Tesseract. Tesseract came close to Apple Vision on words and fell between the two on identifiers on scans. `easyocr` needs a separate install and, like `tesseract`, stops with a message when it isn't installed; it misread several times as many words as the others and was much slower, so we don't recommend it. Each document's **Details** tab says which engine read it. |
| OCR languages | English | Languages Apple Vision first reads scanned pages in, as codes such as `en-US,fr-FR`. Watchdog then [detects each document's language](how-it-works.md#the-documents-language) and reads its scanned pages again in it, so this decides the reading only when it can't tell, on pages with too little text. |
| Garbled-text threshold | `0.6` | One of three signals Watchdog uses to decide a PDF page's text layer is unreadable and needs OCR; at least two must agree, so dense but readable tables are not sent through OCR. |

### Pre-processing

| Field | Default | What it controls |
|---|---|---|
| Pre-processing workers | `auto` | Files read in parallel. `auto` adapts to the batch. |
| Chunk size | `40` | Pages per chunk when a large PDF is split for parallel reading. Scanned pages read at a higher resolution go in smaller chunks, so each holds about as much as 40 pages at 216 DPI. |
| Chunk workers | `auto` | Parallel workers for one large PDF's chunks. Workers and chunk workers multiply, so pin both low on a modest computer. |
| Chunk timeout | `300` | Seconds before a chunk is stopped. |
| PDF repair timeout | `120` | Seconds each repair step may take when a PDF is encrypted or damaged and Watchdog tries to read a repaired copy. Past it, the file is set aside as unreadable. |
| Table structure | on | Table detection on PDFs. Turn it off to speed up text-only documents. |

### Transcription

| Field | Default | What it controls |
|---|---|---|
| Transcription model | `medium` | The speech-recognition model: `medium`, `large-v3-turbo`, `small` or `distil-large-v3` (English only). |
| Transcription language | `auto` | The recordings' language, as a code such as `en` or `fr`; `auto` detects it from the start of each recording. |

All the models are close on clear speech. The difference shows on a bad line, a busy room or an unusual name, which is most of what a reporter records, so the default is the most accurate rather than the fastest. In Watchdog's tests on a four-core computer, `medium` (1.5 GB) took 20 to 35 minutes for an hour of audio and got the most names right; `small` (486 MB) took 11 to 16 minutes but made about twice as many errors on poor audio. A change affects recordings added afterwards. Set a language when detection picks the wrong one, for example on a recording that opens with music.

### Claude subscription

| Field | Default | What it controls |
|---|---|---|
| Allow extra usage | off | What happens when your subscription's usage limit is reached and your Claude account has extra usage turned on. Off, Watchdog stops at the first call extra usage pays for. On, it carries on, and extra usage is charged at API rates; see [Claude: subscription or API key](#claude-subscription-or-api-key). |

### Processing

| Field | Default | What it controls |
|---|---|---|
| <a id="auto-approve"></a>Auto-approve | off | Skips the public-records pause when every step of the run uses your Claude subscription, showing a one-line notice instead. A run where any step uses a paid API key always asks, because it costs money; a subscription is not the more private route ([what each provider may do](#what-each-provider-may-do-with-your-text)). Turn it on only if you already check that what you add is public record. |
| Extraction concurrency | `20` (`3` on a Claude subscription) | Documents extracted at once. |
| Extraction token budget | `auto` | A cap on tokens per minute. `auto` uses the limit your provider reports; a Claude subscription reports none, so there it sets no cap. |
| Classify pages | `3` | Opening pages shown to the classifier. In testing, 3 found the right type more often than 5. Raise it if your documents often start with several cover pages. |
| Default skill | *(unset)* | Pins one [record skill](how-it-works.md#record-skills) for every document, skipping classification. |
| Section token threshold / budget / overlap | `auto` / `auto` / `auto` | How a very large document is split into sections for extraction. `auto` sizes sections from the extractor's context window and keeps each request under any price step; Claude Haiku 5.5 splits a document sooner (above about 35,000 tokens of text, or some 45 pages of a report) and into smaller sections (about 17,500 tokens each), because it found more facts that way in Watchdog's tests. Leave them on `auto`. |
| Empty-extraction minimum words | `500` | A document with more words than this that comes back with no facts is retried once, then failed, rather than accepted as empty. |
| <a id="thin-extraction-words-per-fact"></a>Thin-extraction words per fact | `1000` | A document whose extraction keeps fewer than one fact for every this many words of text is added, but marked **Few facts** with a [Retry extraction](using-watchdog.md#few-facts-and-retry-extraction) button. A healthy extraction keeps about one fact per 250 words. Nothing is retried or spent unless you choose to. Raise it to warn less often; `0` turns the warning off. |
| <a id="unreadable-text-letter-share"></a>Unreadable-text letter share | `0.1` | A page whose text has fewer than this share of words containing a letter, and is mostly codes or symbols rather than figures, is counted as unreadable: the document is added but marked **Unreadable text** (see [Text could not be read](using-watchdog.md#text-could-not-be-read)). Tables are not checked. Lower it to warn less often; `0` turns the warning off. |
| <a id="the-verification-pass"></a>Verify extraction | off | The second-read check: re-reads each document straight after extraction and adds material facts the first read missed. It can add restatements or minor details, which is why it is off by default. Not available with batch mode. |

### Model options

Each step's model is chosen in the **Models** table under **Models & keys**, not here. The finishing step's housekeeping covers entity matching and contradictions, filing facts and relationships under the right entity, grouping relationship wordings and request sources, the timeline, settling dates code could not read, and **Re-check contradictions**: short judgement calls, where a cheaper model is often enough. Its writing covers entity summaries and the briefing, where a stronger model shows most.

| Field | Default | What it controls |
|---|---|---|
| Classifier effort | `low` | How hard the classifier thinks. |
| Extractor effort | `high` | How hard the extractor thinks. |
| Finalizer effort | *(unset)* | Left unset, the model uses its own default. |
| Verifier effort | `low` | How hard the second-read check thinks. It always runs on the extractor model. |
| Local model URL / Local context window | *(unset)* / `8000` | The address and context window of a [local model](#local-and-self-hosted-models). |
| OpenRouter URL | `https://openrouter.ai/api/v1` | Change only to point at an OpenRouter-compatible proxy. |

### Deduplication

| Field | Default | What it controls |
|---|---|---|
| Duplicate threshold | `0.85` | Similarity at which two documents are flagged as near-duplicates. |
| Shingle size | `3` | Word-sequence length used for the comparison. Changing it invalidates existing fingerprints. |

### Search

| Field | Default | What it controls |
|---|---|---|
| Embedding model | `BAAI/bge-small-en-v1.5` | The local model that indexes passages for search by meaning. After changing it, run **Rebuild the search index** under Activity → Maintenance. |
| Reranker model | `BAAI/bge-reranker-base` | The local model that re-orders results. `none` turns it off. |

### Web archiving

| Field | Default | What it controls |
|---|---|---|
| Tell websites Watchdog is downloading | off | Off, a site Watchdog downloads from sees an ordinary web browser. On, it sees Watchdog's name and a link to its project page. Either way the visit comes [from your own connection](using-watchdog.md#what-the-site-can-see). |
| Save to the Wayback Machine | off | Also submits every source from Web research or **Fetch Links** to the Internet Archive's [Wayback Machine](https://web.archive.org), and records the snapshot's address, giving you a citable copy if the original changes. The copy is public and dated, so anyone can see that the page was saved. Best-effort; it never blocks a download. |
| Wayback access key / secret key | *(unset)* | A free pair from [archive.org/account/s3.php](https://archive.org/account/s3.php). Stored encrypted, like your API keys, and used only by Watchdog itself: when it downloads sources, and when you ask Claude to save a page to the Wayback Machine, which it does through Watchdog without ever seeing the keys. |

### Verification

| Field | Default | What it controls |
|---|---|---|
| Your name | `Journalist` | The name recorded with each fact you mark Verified, Disputed or Can't verify. |

### Conversations

| Field | Default | What it controls |
|---|---|---|
| Ask Claude spending limit | `5` | The most one Ask Claude conversation may cost, in US dollars; `0` for no limit. See [A spending limit for one conversation](#a-spending-limit-for-one-conversation). |
| Web research spending limit | `10` | The same, for one Web research conversation. |
| Let Claude read your notes | off | Whether Claude may read [your own notes](using-watchdog.md#history-and-your-notes), and the notes on facts you have marked, in Ask Claude and Web research. |

### Privacy

| Field | Default | What it controls |
|---|---|---|
| Telemetry | on | Keeps a local record of every model call (`telemetry.db` in Watchdog's settings folder): model, tokens, cost, time, and the investigation and file each call was about. It also keeps the cost estimate each processing run started on, and how long each file took to read on this computer: its pages, the time each reading step took, and whether the graphics processor did the work. Watchdog reads this record when a new investigation has no runs of its own to base an estimate on. It never leaves your computer and holds no document text, but it lists your documents' names, so keep it out of shared folders and backups. |

### Troubleshooting

| Field | Default | What it controls |
|---|---|---|
| <a id="save-model-reasoning"></a>Save model reasoning | off | Saves what the model wrote while thinking, with each model call, in every investigation from then on: in the investigation's folder under `.watchdog/reasoning/`, with the call's task, file name, model, effort, why it stopped and its token counts. Claude and DeepSeek models return their reasoning; OpenAI and Gemini models return none, so only the call's details are saved for them. It costs nothing extra and changes no result. The reasoning can restate what your documents say, so share it only with someone you would show the documents to, and it takes disk space with every run. Turn it on only to reproduce a problem; see [Sharing debugging information](troubleshooting.md#sharing-debugging-information). |

### App panels

- **Models & keys.** The Models table (each step's model, and what pays for it); Billing: how adding documents and Ask Claude and Research pay for Claude; each provider's keys, with their spending limits; see [Claude: subscription or API key](#claude-subscription-or-api-key) and [Your keys](#your-keys).
- **Folder access.** The folders Watchdog may change; see [Folder access](using-watchdog.md#folder-access).
- **Version history.** How much history the open investigation keeps, and **Clear history…**; see [History and your notes](using-watchdog.md#history-and-your-notes).
- **Record skills.** Every skill, to read, and the folder for your own; see [Record skills](how-it-works.md#record-skills).
- **Appearance.** Light, dark or system theme, and details of the engine the app runs.
- **Check vaults.** Checks every investigation's folder, and lists [conversations left from investigations deleted earlier](using-watchdog.md#what-deleting-an-investigation-removes).
- **Setup.** The state of the engine, the models, the helper tools, the add-ons and the folders Watchdog uses. **Repair or reinstall the engine** reinstalls it without touching your investigations, settings or models. **Download missing models** fetches any that failed to download, and **Download now** fetches the transcription model, or installs the capture browser, ahead of time.
- **About.** The app's version and the engine's, the one to give when reporting a problem.
