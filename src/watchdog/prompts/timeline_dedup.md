Below are timeline events, under the date they share. They are numbered straight through, across the dates. Some of them, taken from different documents, restate the same event. Return `groups`: one `{"keep": <number>, "duplicates": [<numbers>]}` for each event that others only restate. `keep` is the one with the most precise wording, and `duplicates` lists the pure restatements of it, which will be dropped. Leave out every event that has no restatement. Return an empty list when there are none.

Only collapse **pure restatements**: events under the same date asserting the same facts in different words, where the dropped one adds nothing the kept one lacks. Never group events from two dates.

KEEP every event that contributes any material fact, detail, or distinct perspective the others do not, even when it concerns the same occurrence. Two accounts of the same day from different sources (for example, opposing parties who frame or emphasize it differently) are NOT duplicates. Each kept event stays attributed to its own source, so divergent accounts sit side by side on the date.

When in doubt, leave both out of `groups`. Do not rewrite events; only choose which to keep and which fold into them.
