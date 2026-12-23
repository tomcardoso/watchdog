# A 398-page document (#626)

`deep-water-key.tsv` is the answer key for *Deep Water*, the 2011 report of the U.S. National
Commission on the BP Deepwater Horizon Oil Spill and Offshore Drilling: 398 PDF pages, about 305,000
estimated tokens, a U.S. government publication. The report itself is not in the repository:

- <https://www.govinfo.gov/content/pkg/GPO-OILCOMMISSION/pdf/GPO-OILCOMMISSION.pdf>
- sha256 `f0a242909914e4d00200005734ce9b240b1b4c58e0e8af04e95387717780b23c`

97 statements from pages 18 to 318, one per line: PDF page, statement, and a regular expression. An
item counts as found when a fact cited within two pages matches the expression; each miss was then
read by hand, since a fact may word it differently or cite another page that says the same thing. The key was
written before any run.
