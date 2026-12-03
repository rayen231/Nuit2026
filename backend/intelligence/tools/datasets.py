"""Deterministic dataset tools (pandas). Row numbers: row 0 is the header, first data row is 1."""
import json
import re
from typing import Any

import pandas as pd
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

from intelligence.tools.documents import ToolContext, guarded

NUM = re.compile(r"^-?\d+(?:[.,]\d+)?$")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FR_DATE = re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


class CellChangeIn(BaseModel):
    row: int = Field(description="Row number as shown by the tools (header = 0, first data row = 1)")
    column: str = Field(description="Column name")
    value: str


def _js(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def infer_type(values: list[str]) -> str:
    vals = [v.strip() for v in values if v.strip()]
    if not vals:
        return "empty"
    if all(NUM.match(v) for v in vals):
        return "numeric"
    if all(ISO_DATE.match(v) or FR_DATE.match(v) for v in vals):
        return "date"
    if all(EMAIL.match(v) for v in vals):
        return "email"
    return "text"


def build_dataset_tools(ctx: ToolContext) -> dict[str, BaseTool]:
    canon = ctx.canon

    def table(element_id: str):
        el = canon.by_id(element_id)
        rows = el.data.get("rows") if el is not None and el.type == "table" else None
        if not rows:
            raise ValueError(f"'{element_id}' is not a dataset/table element")
        header, body = rows[0], rows[1:]
        df = pd.DataFrame(body, columns=header, dtype=str).fillna("")
        df.index = range(1, len(df) + 1)  # real row numbers
        return df

    def col(df: pd.DataFrame, name: str) -> str:
        if name in df.columns:
            return name
        low = {c.lower().strip(): c for c in df.columns}
        if name.lower().strip() in low:
            return low[name.lower().strip()]
        raise ValueError(f"Unknown column '{name}'. Columns: {', '.join(df.columns)}")

    def safe(fn):
        try:
            return _js(fn())
        except Exception as exc:  # noqa: BLE001 - returned to the model as a recoverable error
            return f"Error: {exc}"

    @tool
    def inspect_dataset(element_id: str) -> str:
        """Schema of a dataset/table: columns, inferred types, missing counts, unique counts, samples."""
        def go():
            df = table(element_id)
            cols = []
            for c in df.columns:
                vals = df[c].tolist()
                cols.append({"column": c, "type": infer_type(vals),
                             "missing": int((df[c].str.strip() == "").sum()),
                             "unique": int(df[c].nunique()), "sample": vals[:3]})
            return {"element_id": element_id, "n_rows": len(df), "n_columns": len(df.columns),
                    "columns": cols, "note": "row numbers: header=0, first data row=1"}
        return safe(go)

    @tool
    def inspect_column(element_id: str, column: str) -> str:
        """Statistics of one column: top values, numeric stats, formats."""
        def go():
            df = table(element_id)
            c = col(df, column)
            vals = df[c]
            out: dict[str, Any] = {"column": c, "type": infer_type(vals.tolist()),
                                   "top_values": vals[vals.str.strip() != ""].value_counts().head(10).to_dict()}
            nums = pd.to_numeric(vals.str.replace(",", ".", regex=False), errors="coerce").dropna()
            if len(nums) >= max(3, len(vals) // 2):
                out["numeric"] = {"min": float(nums.min()), "max": float(nums.max()),
                                  "mean": round(float(nums.mean()), 3), "median": float(nums.median())}
            return out
        return safe(go)

    @tool
    def detect_missing_values(element_id: str) -> str:
        """Rows with empty cells, per column (row numbers)."""
        def go():
            df = table(element_id)
            res = {c: [int(i) for i in df.index[df[c].str.strip() == ""]] for c in df.columns}
            return {"missing_by_column": {c: r for c, r in res.items() if r}}
        return safe(go)

    @tool
    def detect_duplicates(element_id: str, columns: list[str] | None = None) -> str:
        """Duplicate rows. Without columns: identical rows. With columns (e.g. name+email): same key."""
        def go():
            df = table(element_id)
            keys = [col(df, c) for c in columns] if columns else list(df.columns)
            norm = df[keys].apply(lambda s: s.str.strip().str.casefold())
            groups = []
            for _, grp in norm[norm.duplicated(keep=False)].groupby(keys, sort=False):
                groups.append({"rows": [int(i) for i in grp.index],
                               "values": {k: df.loc[grp.index[0], k] for k in keys}})
            return {"key_columns": keys, "duplicate_groups": groups,
                    "note": "keep the first row of each group, propose deleting the others"}
        return safe(go)

    @tool
    def detect_outliers(element_id: str, column: str) -> str:
        """Numeric outliers (IQR rule) and impossible values (negative) in a column."""
        def go():
            df = table(element_id)
            c = col(df, column)
            nums = pd.to_numeric(df[c].str.replace(",", ".", regex=False), errors="coerce")
            valid = nums.dropna()
            if len(valid) < 4:
                return {"column": c, "note": "not enough numeric values"}
            q1, q3 = valid.quantile(0.25), valid.quantile(0.75)
            iqr = q3 - q1
            lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
            return {"column": c, "bounds": [float(lo), float(hi)],
                    "outliers": [{"row": int(i), "value": df.loc[i, c]} for i in valid.index[(valid < lo) | (valid > hi)]],
                    "negative": [{"row": int(i), "value": df.loc[i, c]} for i in valid.index[valid < 0]],
                    "non_numeric": [{"row": int(i), "value": df.loc[i, c]} for i in nums.index[nums.isna() & (df[c].str.strip() != "")]]}
        return safe(go)

    @tool
    def validate_column(element_id: str, column: str, kind: str) -> str:
        """Check a column format. kind: email | date | integer | non_negative_number | age (0-120)."""
        def go():
            df = table(element_id)
            c = col(df, column)
            bad = []
            fmts: dict[str, list[int]] = {}
            for i, v in df[c].items():
                v = v.strip()
                if not v:
                    continue
                ok = True
                if kind == "email":
                    ok = bool(EMAIL.match(v))
                elif kind == "date":
                    f = "iso" if ISO_DATE.match(v) else "dd/mm/yyyy" if FR_DATE.match(v) else None
                    ok = f is not None
                    if f:
                        fmts.setdefault(f, []).append(int(i))
                elif kind == "integer":
                    ok = bool(re.fullmatch(r"-?\d+", v))
                elif kind == "non_negative_number":
                    ok = bool(NUM.match(v)) and float(v.replace(",", ".")) >= 0
                elif kind == "age":
                    ok = bool(re.fullmatch(r"\d{1,3}", v)) and 0 <= int(v) <= 120
                else:
                    raise ValueError("kind must be email|date|integer|non_negative_number|age")
                if not ok:
                    bad.append({"row": int(i), "value": v})
            out: dict[str, Any] = {"column": c, "kind": kind, "invalid": bad}
            if kind == "date":
                out["formats_found"] = {k: v for k, v in fmts.items()}
                out["mixed_formats"] = len(fmts) > 1
            return out
        return safe(go)

    @tool
    def detect_inconsistent_values(element_id: str, column: str) -> str:
        """Variants of the same category (case, accents, surrounding spaces), e.g. Lyon / lyon / LYON ."""
        def go():
            df = table(element_id)
            c = col(df, column)
            groups: dict[str, dict[str, list[int]]] = {}
            for i, v in df[c].items():
                if not v.strip():
                    continue
                key = re.sub(r"\s+", " ", v.strip()).casefold()
                groups.setdefault(key, {}).setdefault(v, []).append(int(i))
            return {"column": c, "inconsistent": [
                {"canonical_suggestion": max(variants, key=lambda x: (len(variants[x]), x.strip() == x)).strip(),
                 "variants": {k: v for k, v in variants.items()}}
                for variants in groups.values() if len(variants) > 1]}
        return safe(go)

    @tool
    def query_dataset(element_id: str, column: str, op: str, value: str, limit: int = 20) -> str:
        """Filter rows. op: eq | ne | contains | gt | lt | empty."""
        def go():
            df = table(element_id)
            c = col(df, column)
            s = df[c]
            if op == "empty":
                mask = s.str.strip() == ""
            elif op in ("gt", "lt"):
                nums = pd.to_numeric(s.str.replace(",", ".", regex=False), errors="coerce")
                v = float(value.replace(",", "."))
                mask = nums > v if op == "gt" else nums < v
            elif op == "contains":
                mask = s.str.contains(value, case=False, regex=False)
            elif op in ("eq", "ne"):
                mask = s.str.strip().str.casefold() == value.strip().casefold()
                mask = mask if op == "eq" else ~mask
            else:
                raise ValueError("op must be eq|ne|contains|gt|lt|empty")
            hit = df[mask].head(max(1, min(limit, 50)))
            return {"matches": int(mask.sum()), "rows": [{"row": int(i), **r.to_dict()} for i, r in hit.iterrows()]}
        return safe(go)

    @tool
    def get_rows(element_id: str, rows: list[int]) -> str:
        """Fetch specific rows by number (header=0)."""
        def go():
            df = table(element_id)
            return [{"row": int(r), **df.loc[r].to_dict()} for r in rows[:30] if r in df.index]
        return safe(go)

    @tool
    def audit_dataset(element_id: str) -> str:
        """FULL deterministic audit in ONE call: missing values, duplicates, invalid/mixed formats,
        outliers, inconsistent categories. Each issue has `row_text` you can copy verbatim as evidence."""
        def go():
            df = table(element_id)
            text = {int(i): " | ".join(r.tolist()) for i, r in df.iterrows()}
            issues: list[dict] = []

            def add(kind: str, column: str | None, rows: list[int], detail: str) -> None:
                if rows:
                    issues.append({"issue": kind, "column": column, "rows": rows[:25], "detail": detail,
                                   "row_text": text[rows[0]]})

            for c in df.columns:
                name = c.lower()
                vals = df[c].tolist()
                kind = infer_type(vals)
                add("missing_value", c, [int(i) for i in df.index[df[c].str.strip() == ""]], "empty cells")
                if "mail" in name:
                    bad = [int(i) for i, v in df[c].items() if v.strip() and not EMAIL.match(v.strip())]
                    add("invalid_email", c, bad, "does not look like an email address")
                if "date" in name:
                    iso = [int(i) for i, v in df[c].items() if ISO_DATE.match(v.strip())]
                    fr = [int(i) for i, v in df[c].items() if FR_DATE.match(v.strip())]
                    if iso and fr:
                        add("mixed_date_formats", c, fr, f"{len(fr)} dd/mm/yyyy vs {len(iso)} ISO yyyy-mm-dd")
                if name in ("age", "âge") or name.startswith("age"):
                    bad = [int(i) for i, v in df[c].items() if v.strip() and not (re.fullmatch(r"\d{1,3}", v.strip()) and int(v) <= 120)]
                    add("impossible_value", c, bad, "age must be 0-120")
                if kind == "numeric":
                    nums = pd.to_numeric(df[c].str.replace(",", ".", regex=False), errors="coerce")
                    if any(k in name for k in ("montant", "amount", "prix", "price", "total", "don")):
                        add("negative_amount", c, [int(i) for i in nums.index[nums < 0]], "negative amount")
                    valid = nums.dropna()
                    if len(valid) >= 8 and name not in ("id",) and not name.startswith("id"):
                        q1, q3 = valid.quantile(0.25), valid.quantile(0.75)
                        hi = q3 + 3 * (q3 - q1)
                        add("extreme_outlier", c, [int(i) for i in valid.index[valid > hi]], f"value above {hi:.0f} (3xIQR)")
                if kind == "text" and 1 < df[c].nunique() <= max(3, len(df) // 2) and "mail" not in name and "nom" not in name:
                    groups: dict[str, set[str]] = {}
                    for v in vals:
                        if v.strip():
                            groups.setdefault(re.sub(r"\s+", " ", v.strip()).casefold(), set()).add(v)
                    rows = [int(i) for i, v in df[c].items() if v.strip() and len(groups[re.sub(r"\s+", " ", v.strip()).casefold()]) > 1 and v != max(groups[re.sub(r"\s+", " ", v.strip()).casefold()], key=lambda x: (x.strip() == x, x[:1].isupper() and x[1:].islower()))]
                    add("inconsistent_category", c, rows, "case/space variants of the same value")
            norm = df.apply(lambda s: s.str.strip().str.casefold())
            exact = norm[norm.duplicated(keep="first")]
            add("duplicate_row", None, [int(i) for i in exact.index], "identical to an earlier row (keep the first)")
            name_cols = [c for c in df.columns if any(k in c.lower() for k in ("nom", "name", "mail"))]
            if name_cols:
                dup_key = norm[norm.duplicated(subset=name_cols, keep=False) & ~norm.duplicated(keep=False)]
                add("same_entity_different_row", None, [int(i) for i in dup_key.index],
                    f"same {'+'.join(name_cols)} on several rows (maybe a real second record: do NOT delete)")
            return {"n_rows": len(df), "columns": list(df.columns), "issues": issues,
                    "note": "row numbers: header=0; quote `row_text` verbatim in report_finding evidence"}
        return safe(go)

    def _evidence_for(element_id: str, rows: list[int], explanation: str) -> list[dict]:
        return [{"source_id": ctx.doc_id, "location": f"{canon.by_id(element_id).source.locator}, rows {sorted(set(rows))[:12]}",
                 "explanation": explanation}]

    @tool
    def propose_cell_changes(element_id: str, changes: list[CellChangeIn], rationale: str,
                             other_options: list[list[CellChangeIn]] | None = None) -> str:
        """Propose cell corrections: `changes` = list of {row, column, value} (one option);
        optionally `other_options` = more alternative change lists. One proposal per kind of fix
        (e.g. all city normalisations together). You never change data; a human reviews.
        Row numbers: header=0, first data row=1."""
        alternatives = [changes, *(other_options or [])]

        def go():
            df = table(element_id)
            header = list(df.columns)
            alts, touched = [], []
            for opt in alternatives:
                changes = []
                for ch in opt:
                    changes.append({"row": ch.row, "col": header.index(col(df, ch.column)), "value": ch.value})
                    touched.append(ch.row)
                alts.append({"changes": changes})
            p = ctx.create_proposal({
                "document_id": ctx.doc_id, "base_version": ctx.version, "operation": "change_cells",
                "target": {"element_id": element_id}, "alternatives": [{"content": a} for a in alts],
                "rationale": rationale, "task_id": ctx.task_id,
                "evidence": _evidence_for(element_id, touched, rationale)})
            ctx.say("proposal_created", proposal_id=p["id"], operation="change_cells",
                    target={"element_id": element_id}, fact_preservation=p["validation"]["fact_preservation"],
                    alternatives=len(p["alternatives"]))
            return {"proposal_id": p["id"], "status": p["status"]}
        return guarded(ctx, go)

    @tool
    def propose_delete_rows(element_id: str, rows: list[int], rationale: str) -> str:
        """Propose deleting rows (e.g. exact duplicates; keep the first occurrence). Needs human confirmation."""
        def go():
            p = ctx.create_proposal({
                "document_id": ctx.doc_id, "base_version": ctx.version, "operation": "delete_rows",
                "target": {"element_id": element_id}, "alternatives": [{"content": {"rows": rows}}],
                "rationale": rationale, "task_id": ctx.task_id,
                "evidence": _evidence_for(element_id, rows, rationale)})
            ctx.say("proposal_created", proposal_id=p["id"], operation="delete_rows",
                    target={"element_id": element_id}, fact_preservation="not_applicable", alternatives=1)
            return {"proposal_id": p["id"], "status": p["status"]}
        return guarded(ctx, go)

    tools = [audit_dataset, inspect_dataset, inspect_column, detect_missing_values, detect_duplicates, detect_outliers,
             validate_column, detect_inconsistent_values, query_dataset, get_rows,
             propose_cell_changes, propose_delete_rows]
    return {t.name: t for t in tools}
