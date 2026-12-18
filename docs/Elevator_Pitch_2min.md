# padb-tools: the two-minute pitch

*Spoken length about two minutes (roughly 300 words). Read it aloud once; the bracketed notes are for the speaker, not the audience.*

---

**The problem.** Every day our stations put millions of measurements into PADB. When a unit fails, or a spec looks wrong, the engineer has to find out which units, which conditions and which frequencies are involved. That used to mean hours of exporting, plotting and filtering by hand, and the answer was hard to repeat next week.

**What padb-tools does.** It takes the data straight from PADB, or from the parquet files padbloader writes from Oracle, and turns it into interactive pages an engineer opens from the network share. No server, no install, no internet. Filter by site, temperature, serial number or any test condition, and the plot, the pass/fail and the statistics tables all change together, so what you see is always the same set of measurements.

[Pause. Show one page: filter to one serial, point at the failing marker and the table agreeing.]

**Big data.** When a file is too large for a web page, a local viewer keeps a compact copy and serves zoomed, filtered slices, with the same plots for any frequency band. A memory setting keeps it from taking over the machine.

**Is the spec right?** Spec assessment looks at the same data and says whether a limit is too tight, too loose or about right, with the statistics behind it. It never changes data; only decisions a person approves are applied.

**Why you can trust it.** There are more than 80 automated checks, each one shown to fail when the code is deliberately broken. Every change is compared, byte for byte, against the previous release on the SG6311A reference pages, so a published result cannot shift quietly. Fast checks run before every release and the full set runs overnight.

**What it gives you.** Minutes instead of days from new data to a decision, the same method across products and sites, and engineers spending their time on the engineering question instead of on plotting.

**Try it.** Start the web app, drop in a padbloader parquet file, tick the tests, and press Generate. The first page is usually ready in a few minutes.

---

### If you only have thirty seconds

padb-tools turns PADB measurements into interactive pages where the plot, the pass/fail and the statistics always agree, and it tells you whether the spec itself is reasonable. It is checked by more than 80 automated tests and compared against the previous release on every change, so the answers can be trusted.

### Likely questions

| Question | Short answer |
|---|---|
| Does it replace PADB? | No. It reads PADB's data (directly, or through padbloader) and presents it. PADB-R.exe is optional for parquet files. |
| Is it only for the SG6311A? | It was built and proven on the SG6311A. Nothing in it is product-specific; other groups use their own pods. The SG6311A reference output is protected first. |
| Where do the results live? | On the network share, as self-contained HTML pages; nothing needs installing to read them. |
| Can it change our data or our specs? | No. Assessment only recommends. A limit changes only when a person approves that decision. |
| How is it kept correct? | Automated checks that must fail on a broken version, plus a byte-for-byte comparison against the previous release on the reference data. |
