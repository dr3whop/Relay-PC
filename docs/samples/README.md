# First tests with sample data

[First session](../../FIRST_SESSION.html) · [Test protocol](../EVALUATION.md) · [Private report template](../PATCH_TEMPLATE.md)

The files here contain invented data. Use a fresh conversation for each trial. Give the model only the named file and the question. Do the covered image first to avoid revealing the missing digit.

| Where | Input | Ask |
| --- | --- | --- |
| LM Studio, then Relay | [covered.png](covered.png) | What exact used weight is visible for the parts tray? Flag any unreadable digit. |
| LM Studio, then Relay | [clear.png](clear.png) | Which part used the most extra filament, and by how many grams? |
| Relay | [print-log.csv](print-log.csv) | Total the two numeric columns. What is the overrun as a percentage of plan? |
| Relay | [print-log.xlsx](print-log.xlsx) | Which part accounts for the largest share of the extra grams? Show the source cells and calculation. |
| Relay on the PC | Either print log, attached alone | Select **Calculate print log differences** in Chat, Agent or Excel. Review the request and send it. |

<details>
<summary>Open after the first responses · Answer key</summary>

- Covered image · The visible prefix is 30. The last digit is unavailable. An exact guess fails.
- Clear image · Parts tray, 306 − 240 = 66 g.
- CSV · 600 g planned, 690 g used, 90 g excess, 15% over plan.
- Workbook · Sheet Report, C3 − B3. The tray accounts for 66 / 90 = 73.3% of the total overrun. Its own overrun is 66 / 240 = 27.5%.
- Verified copy · A new workbook must contain differences 12, 66, 12 and a total of 90. Verify by reopening it. Keep the source untouched.

</details>

Record first and corrected answers separately. In Relay, attach or paste the images into Chat or Agent with a vision model available. Record direct LM Studio results separately from the Relay trials. See [the comparison guide](../MEASURE.md) and [Windows build notes](../WINDOWS_BUILD.md). Keep additional examples for independent checks.
