"""
graph.py
Paso 8 — Transitive record linkage via undirected connected components
(Union-Find / Disjoint Set Union, zero external graph-library dependencies).

Only records classified under the 4 valid auto-link match types participate in
the bipartite graph (Row <-> full_name_clean, Row <-> id_number).
Unmatched records and the 2 manual-review alert categories (Possible ID Typo,
Homonym) are kept isolated as independent `UNIQUE_XXXX` entities so false
positives never over-merge distinct individuals.
"""

from __future__ import annotations

import pandas as pd

from .matching import VALID_LINK_MATCH_TYPES

_NON_VALUE_SENTINELS = {"", "Missing", "Not Applicable"}


class _UnionFind:
    """Path-compressed Union-Find for O(N alpha(N)) connected components."""

    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        parent = self._parent
        if x not in parent:
            parent[x] = x
            return x
        root = x
        while parent[root] != root:
            root = parent[root]
        curr = x
        while parent[curr] != root:
            nxt = parent[curr]
            parent[curr] = root
            curr = nxt
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self._parent[rb] = ra


def assign_patient_groups(
    df_wide: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Build connected components over valid-match records and assign `grupo_paciente_id`
    (`GRP_0001`... for linked clusters; `UNIQUE_0001`... for isolated records & alerts).

    Returns
    -------
    (df_grouped, linked_match_summary, traceability_table, clusters_audit)
    """
    work = df_wide.copy().reset_index(drop=True)

    is_linked = work["duplicate_match_type"].isin(VALID_LINK_MATCH_TYPES)
    uf = _UnionFind()

    # Build bipartite edges: ROW_<i> <-> NAME::<full_name_clean> and ROW_<i> <-> ID::<id_number>
    for idx in work.index[is_linked]:
        row_node = f"ROW_{idx}"
        uf.find(row_node)

        name_val = str(work.at[idx, "full_name_clean"]).strip() if "full_name_clean" in work.columns and pd.notna(work.at[idx, "full_name_clean"]) else ""
        if name_val and name_val not in _NON_VALUE_SENTINELS:
            uf.union(row_node, f"NAME::{name_val}")

        id_val = str(work.at[idx, "id_number"]).strip().upper() if "id_number" in work.columns and pd.notna(work.at[idx, "id_number"]) else ""
        if id_val and id_val not in _NON_VALUE_SENTINELS:
            uf.union(row_node, f"ID::{id_val}")

    # Map each connected component root to consecutive 1-based group numbers
    root_to_grp_num: dict[str, int] = {}
    grp_counter = 0
    unique_counter = 0
    group_ids: list[str] = []

    for idx in work.index:
        if bool(is_linked.at[idx]):
            root = uf.find(f"ROW_{idx}")
            if root not in root_to_grp_num:
                grp_counter += 1
                root_to_grp_num[root] = grp_counter
            group_ids.append(f"GRP_{root_to_grp_num[root]:04d}")
        else:
            unique_counter += 1
            group_ids.append(f"UNIQUE_{unique_counter:04d}")

    work["grupo_paciente_id"] = group_ids
    work["es_duplicado"] = is_linked.values

    # Summary 1: linked duplicate records by match type
    linked_df = work[work["es_duplicado"]]
    if not linked_df.empty:
        vc = linked_df["duplicate_match_type"].value_counts()
        tot_linked = len(linked_df)
        linked_match_summary = pd.DataFrame(
            {
                "duplicate_match_type": vc.index.tolist(),
                "total_registros": vc.values.astype(int),
                "porcentaje": [round((c / tot_linked) * 100, 2) for c in vc.values],
            }
        )
    else:
        linked_match_summary = pd.DataFrame(
            columns=["duplicate_match_type", "total_registros", "porcentaje"]
        )

    # Summary 2: exact patient vs. record traceability table (Paso 8)
    grp_sizes = (
        work.groupby(["grupo_paciente_id", "es_duplicado"], sort=False)
        .size()
        .reset_index(name="n_registros")
    )
    freq = (
        grp_sizes.groupby(["es_duplicado", "n_registros"], sort=True)
        .agg(n_pacientes=("grupo_paciente_id", "count"), total_registros=("n_registros", "sum"))
        .reset_index()
    )
    freq["categoria"] = [
        "Registros Únicos / Alertas (Sin enlazar)"
        if not dup
        else f"Duplicados de {n} apariciones"
        for dup, n in zip(freq["es_duplicado"], freq["n_registros"])
    ]
    traceability = freq[["categoria", "n_pacientes", "total_registros"]].copy()
    total_row = pd.DataFrame(
        [
            {
                "categoria": "TOTAL",
                "n_pacientes": int(traceability["n_pacientes"].sum()),
                "total_registros": int(traceability["total_registros"].sum()),
            }
        ]
    )
    traceability = pd.concat([traceability, total_row], ignore_index=True)

    # Audit table: all linked clusters sorted by grupo_paciente_id
    audit_cols = [
        c
        for c in (
            "grupo_paciente_id",
            "first_name",
            "last_name",
            "id_number",
            "identity_document_type",
            "birthdate_year",
            "institution",
            "duplicate_match_type",
        )
        if c in work.columns
    ]
    clusters_audit = (
        work[work["es_duplicado"]][audit_cols]
        .sort_values(["grupo_paciente_id", "first_name"] if "first_name" in audit_cols else ["grupo_paciente_id"])
        .reset_index(drop=True)
    )

    return work, linked_match_summary, traceability, clusters_audit
