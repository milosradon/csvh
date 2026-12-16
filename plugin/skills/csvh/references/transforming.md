# Transforming originals before delivery

Incoming files often aren't a change set in the table's form: they come as
Excel or another csv dialect, name the columns differently, or write values
in other conventions. They have to be transformed before csvh can deliver
them. Transforming is where silent data damage happens, so do it carefully.

## Ground rules

1. **Never modify the original.** Keep it unchanged in `.csvh/inbox/` and
   write the transformed change set next to it
   (`.csvh/inbox/week10.prices.csv`), or pipe it to `--file -`.
2. **Transform with a script, not by hand**, so the result can be checked
   and redone. Keep one-off scripts outside the work tree (or in
   `.csvh/inbox/`). If the same source will keep coming (a weekly supplier
   file), suggest that the user keeps the script in the repository; don't
   commit it on your own.
3. **Read everything as text.** Never let a library guess types: in pandas
   use `dtype=str, keep_default_na=False` (otherwise `NA`, `null` and empty
   cells turn into `NaN` and come back as `nan`, and integer columns with
   blanks become `1.0`). With Python's `csv` module, everything is text
   already.
4. **Learn the table's conventions before converting.** The values already
   in the table *are* the convention:

   ```
   csvh tables --format json             # path, key, columns
   csvh show --format csv | head -20     # what the values look like
   ```

5. **Map, don't correct.** Convert representations, but don't round, fix
   typos, fill gaps or deduplicate unless the user asked. Report suspicious
   values instead.
6. **Ask when the mapping is ambiguous.** Which column is which, what a
   blank means, which key a source identifier corresponds to: these are the
   user's decisions. Show them the mapping you propose.

## Why conventions matter: cells are compared as exact strings

csvh compares cell values character by character. All of these are changes:

```
~ sku=A-100  price: 0.40 -> 0.4         # trailing zero
~ sku=A-100  currency: CHF -> chf       # case
~ sku=A-100  name: Nut M8 -> 'Nut M8 '  # trailing space
~ sku=A-100  price: 0.40 -> ''          # empty cell = set to empty
```

A convention mismatch shows up in the dry run as updates on (almost) every
row. A key mismatch is worse: `upsert` treats `a-100` as a **new row**
next to `A-100`; `update` and `delete` fail with `no row with key`.

## 1. Storage format

csvh reads UTF-8 (a BOM is fine), separator `;`, `"` quoting, a header in
the first line, no newlines in cells. Anything else must be converted,
except the encoding: `--encoding` reads any other one.

- **Excel (.xlsx, .xls)**: pick the right sheet and ask if there are
  several. Look for a header that is not in row 1, title rows, merged
  cells, hidden rows or columns, subtotal and total rows, notes below the
  data. Excel damages values: lost leading zeros (`00420` → `420`), numbers
  as floats (`12` → `12.0`), long numbers in scientific notation
  (`7.61E+12`), dates as datetimes or serial numbers (`45362`), formulas
  instead of values (with openpyxl use `data_only=True`; that gives the
  values cached at the last save). Read the cells' displayed text where
  possible and compare a few against the original.
- **Other csv dialects**: `,` or tab separators, different quoting,
  `\r\n` line endings. Parse with a real csv parser, never by splitting on
  the separator: quoted cells may contain it.
- **Other encodings**: Windows exports are often cp1252 (prefer it over
  latin-1: it also has `€` and typographic quotes), Excel's "Unicode text"
  is UTF-16. Don't convert the file: pass `--encoding cp1252` to the
  delivery (also `trace --file` and `create --like`), so the delivery record hashes
  the original bytes. csvh doesn't guess: a non-UTF-8 file without
  `--encoding` fails with the byte and line, and it warns when the choice
  looks wrong. Run `--dry` and check that non-ASCII characters (`ä`, `é`,
  `ß`, `€`) look right; mojibake like `Ã¤` means the encoding was wrong.
  If the file also needs other conversions, decode it in your script
  instead and deliver UTF-8.
- **Newlines inside cells** are not allowed in csvh. Ask the user what to
  replace them with (a space, ` / `, …) and report how many cells were
  affected.
- **JSON, XML, fixed width, reports**: flatten to one row per key; if a
  record doesn't map to exactly one row, ask.

## 2. Column names

- Build an **explicit mapping** source column → table column. Show it to
  the user unless it's obvious (`Price` → `price`).
- **Source columns with no table column** are dropped; list them in your
  report. The table's column set is fixed, so csvh can't add a column
  (exit 4). If the dropped data matters, tell the user rather than putting
  it into some other column.
- **Table columns the source doesn't have**: leave them out of the change
  set. For `update` and `upsert` on existing rows they keep their values.
  **Never add them as empty columns**: that blanks every existing value.
  New rows get empty cells for them, which the dry run shows as `''`;
  report that. `snapshot` needs every column, so a partial source can't be
  a snapshot.
- **Key columns** must come out exactly in the table's form. If the
  source uses another identifier (the supplier's article number instead
  of our `sku`), a lookup table is needed: ask for it. Never match keys by
  similarity.
- **Split or combined columns** (`first name` + `last name` vs `name`,
  `12.50 CHF` vs `price` + `currency`): convert only with a rule the user
  agreed to, and check the result for rows that don't fit it.

## 3. Representation conventions

Convert each column to the form the table already uses:

| Kind | Typical differences |
|---|---|
| numbers | decimal comma `0,40`, thousands separators `1'250.00` `1.250,00`, number of decimals, `-5` vs `(5)`, percent `12%` vs `0.12`, units in the cell |
| dates and times | `09.03.2026` vs `2026-03-09`, day/month order (`03/04/2026` is ambiguous: ask), time zones |
| booleans | `yes/no`, `1/0`, `true/false`, `x`/empty |
| empty values | `''`, `NULL`, `-`, `n/a`, `0`: what does the source mean, and what does the table use? |
| text | surrounding spaces, non-breaking spaces, case, Unicode composed vs decomposed (`ä`), typographic quotes and dashes |
| codes | `Switzerland` vs `CH`, `pcs` vs `Stk.`, supplier-specific category codes (need a lookup) |
| keys | leading zeros, case, padding, prefixes (`A-100` vs `A100`) |

**Blank does not mean "unchanged".** In a change set, an empty cell sets
the value to empty. If the source leaves a cell blank to mean "no change"
or "unknown", either fill it with the current value from the table (`csvh
show --format csv`) or leave those rows out of that column's delivery (split
into several deliveries). Ask which the user wants.

## Choosing the command

- Source has only some rows and is meant to change existing ones: use
  **`update`**, not `upsert`. A key that was transformed wrongly then fails
  loudly instead of creating a duplicate row.
- Source has new and existing rows: `upsert`; check every `+` in the dry run.
- Source is a full export and rows missing from it should be deleted:
  `snapshot`, but only if the transformed file has every column and every
  row. A row lost in the transformation (a skipped total line, a bad
  parse) is deleted from the table.
- Mixed operations derived from the source: produce an `_op` column and use
  `apply`.

## Provenance

The delivery record hashes the bytes csvh received, i.e. the **transformed**
file, and `--keep-originals` stores those bytes too, not the user's
original. So name the original in the delivery:

```
csvh update --file week10.prices.csv --label supplier-x \
  -m "Supplier X, week 10 (Preisliste_KW10.xlsx, sheet Preise, converted)"
```

Tell the user that the original file stays in `.csvh/inbox/` (gitignored)
and is not part of the history, in case they want to archive it.

## Checklist before delivering

1. **Row count**: rows in the change set = data rows in the original minus
   rows deliberately skipped (totals, notes). Report every skipped row.
2. **Duplicates**: csvh rejects duplicate keys; if the source has them,
   ask which one wins.
3. **Dry run** with `--dry --summary`, then the full `--dry`:
   - many `~` where few changes were expected → a convention mismatch;
   - `+` where updates were expected → a key mismatch;
   - `+` rows with `''` cells → columns the source didn't have;
   - `-` in a snapshot → check each one is really gone from the source.
4. **Spot-check** a few changed rows against the original file by eye.
5. **Report to the user** before the real delivery: the source file and
   sheet, the column mapping, the conversions applied, dropped columns and
   rows, values you weren't sure about, and the dry-run counts.
