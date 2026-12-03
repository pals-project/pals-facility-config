#!/usr/bin/env python3
"""Generate the BtA magnet transfer functions and excitations from BNL's bta.conversions.bmad.

Writes the three Facility lists (transfer_functions, magnet_excitations,
excitation_relations) for examples/narad_bta_instance.yaml:

    uv run python3 src/generate_bta_transfer_functions.py \\
        --conversions path/to/bta.conversions.bmad \\
        --instance examples/narad_bta_instance.yaml \\
        --output bta_transfer_functions.yaml

With --append, the lists are appended to the end of the instance file instead
(under `facility:`, which must be the file's last top-level key), so the rest of
the file is left byte for byte as it was.

Inputs:
  * bta.conversions.bmad (BNL, L. Lin, Aug 2023; NOT in this repository): the
    polynomial current-to-field coefficients for the narrow and broad quadrupole
    types and the correctors, the K1 sign of each quadrupole, and which corrector
    uses which curve.
  * The BtA instance: magnet ids, lengths, field parameter groups, and the
    setpoint/readback signal bindings the excitations point to.

Valid current ranges are not in the BNL file; input_min/input_max are
placeholders (quadrupoles 0-1000 A, correctors -50..50 A). Fitted machine knobs
(BNL F0, F1, F2) are not hardware facts and are left out (scale_factor 1.0).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

# BNL quadrupole names in bta.conversions.bmad -> BtA instance ids
LATTICE_NAME = {
    "Q1": "QV1", "Q2A": "QH2A", "Q2B": "QH2B", "Q3": "QV3", "Q4": "QH4", "Q5": "QV5", "Q6": "QH6",
    "Q7": "QV7", "Q8": "QH8", "Q9": "QV9", "Q10": "QH10", "Q11": "QV11", "Q12": "QH12", "Q13": "QV13",
    "Q14": "QH14", "Q15": "QV15",
}
K1_TO_GRADIENT = {"Q2": "Q2A", "Q2B": "Q2B"}  # Q2K1 sets the Q2A gradient


def parse_conversions(text: str):
    """Return constants, quad family/length, quad polarity, and corrector curve choice."""
    const = {}
    for line in text.splitlines():
        m = re.match(r"\s*([A-Za-z]\w*)\s*=\s*([-+0-9.eE]+)\s*(\*\s*0)?\s*(!.*)?$", line)
        if m:
            const[m.group(1)] = 0.0 if m.group(3) else float(m.group(2))
    # QnG = (NQA|BQA + ...)/LQ1|LQ5  -> family (N narrow, B broad) and length constant
    family = {m.group(1): (m.group(2)[0], m.group(3))
              for m in re.finditer(r"^(Q\w+?)G\s*=\s*\((NQA|BQA).*\)/(LQ\d)", text, re.M)}
    # QnK1 = [-]F0*...  -> polarity
    sign = {m.group(1): (-1 if m.group(2) else 1)
            for m in re.finditer(r"^(Q\w+?)K1\s*=\s*(-?)F0", text, re.M)}
    polarity = {K1_TO_GRADIENT.get(k, k): v for k, v in sign.items()}
    # B_<corrector> = A007|Acor + ...
    corrector = {m.group(1): m.group(2) for m in re.finditer(r"^B_(D[HV]\d+)\s*=\s*(A007|Acor)", text, re.M)}
    return const, family, polarity, corrector


def polynomial(cid, magnet_type, order, unit, coeffs, lo, hi):
    return {"id": cid, "kind": "PolynomialTransferFunction", "magnet_type": magnet_type, "input_unit": "A",
            "multipole_order": order, "output_unit": unit, "input_min": lo, "input_max": hi,
            "sign_convention": "as_given", "monotonic": True, "hysteresis_branch": "unspecified",
            "origin": "fitted",
            "terms": [{"id": f"{cid}/c{n}", "degree": n, "coefficient": c} for n, c in enumerate(coeffs)]}


def build(conversions_text: str, instance: dict):
    const, family, polarity, corrector = parse_conversions(conversions_text)
    fac = instance["facility"]
    components = {c["id"]: c for c in fac["components"]}
    bindings = {}
    for b in fac["signal_bindings"]:
        bindings.setdefault(b["subject"], {})[b["predicate"]] = b["object"]

    curves = [
        polynomial("tf_BtA_narrow_quad", "BtA narrow quadrupole (Q1-Q4, Q15)", 1, "T",
                   [const[k] for k in ("NQA", "NQB", "NQC", "NQD", "NQE")], 0.0, 1000.0),
        polynomial("tf_BtA_broad_quad", "BtA broad quadrupole (Q5-Q14)", 1, "T",
                   [const[k] for k in ("BQA", "BQB", "BQC", "BQD", "BQE")], 0.0, 1000.0),
        polynomial("tf_BtA_DV007", "BtA DV007 corrector", 0, "T_M",
                   [const["A007"], const["B007"], const["C007"]], -50.0, 50.0),
        polynomial("tf_BtA_corrector", "BtA common corrector (DV030, DV120, DH127, DH158, DV181)", 0, "T_M",
                   [const["Acor"], const["Bcor"], const["Ccor"]], -50.0, 50.0),
    ]
    curve_of_family = {"N": "tf_BtA_narrow_quad", "B": "tf_BtA_broad_quad"}
    excitations, relations, notes = [], [], []

    def add(magnet, curve, pol, component):
        x = f"{magnet}/excitation"
        excitations.append({"id": x, "kind": "MagnetExcitation", "field_component": component,
                            "scale_factor": 1.0, "polarity": pol})
        b = bindings.get(magnet, {})
        relations.append({"id": f"{magnet}.has_excitation", "subject": magnet, "predicate": "HasExcitation", "object": x})
        relations.append({"id": f"{x}.curve", "subject": x, "predicate": "UsesTransferFunction", "object": curve})
        if "HasSetpointSignal" in b:
            relations.append({"id": f"{x}.setpoint", "subject": x, "predicate": "HasCurrentSetpointInput",
                              "object": b["HasSetpointSignal"]})
        if "HasReadbackSignal" in b:
            relations.append({"id": f"{x}.readback", "subject": x, "predicate": "HasCurrentReadbackInput",
                              "object": b["HasReadbackSignal"]})
        if "MagneticMultipoleP" in components[magnet]:
            relations.append({"id": f"{x}.field", "subject": x, "predicate": "DeterminesField",
                              "object": components[magnet]["MagneticMultipoleP"]["id"]})
        else:
            notes.append(f"{magnet}: no MagneticMultipoleP group in the instance; DeterminesField left out")

    for q, (fam, length_name) in sorted(family.items(), key=lambda kv: int(re.sub(r"\D", "", kv[0]))):
        magnet = LATTICE_NAME[q]
        length = components[magnet]["LongitudinalPlacementP"]["length"]
        if abs(length - const[length_name]) > 1e-9:
            notes.append(f"{magnet}: instance length {length} != {length_name} {const[length_name]}")
        add(magnet, curve_of_family[fam], polarity[q], "BnL")
    for name, a in corrector.items():
        add(name, "tf_BtA_DV007" if a == "A007" else "tf_BtA_corrector", 1,
            "BsL" if name.startswith("DV") else "BnL")
    return {"transfer_functions": curves, "magnet_excitations": excitations,
            "excitation_relations": relations}, notes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--conversions", required=True, type=Path, help="BNL bta.conversions.bmad")
    ap.add_argument("--instance", required=True, type=Path, help="BtA NARAD instance (read for ids and bindings)")
    ap.add_argument("--output", type=Path, help="write the three lists to this YAML file")
    ap.add_argument("--append", action="store_true", help="append the lists to --instance under facility:")
    args = ap.parse_args()
    if not args.output and not args.append:
        ap.error("give --output, --append, or both")

    text = args.instance.read_text()
    instance = yaml.safe_load(text)
    if any(k in instance["facility"] for k in ("transfer_functions", "magnet_excitations", "excitation_relations")):
        print(f"{args.instance} already has transfer-function lists; not changing it", file=sys.stderr)
        return 1
    lists, notes = build(args.conversions.read_text(), instance)
    body = yaml.safe_dump(lists, sort_keys=False, width=110)
    if args.output:
        args.output.write_text(body)
    if args.append:
        if list(instance)[-1] != "facility":
            print("facility: is not the last top-level key; cannot append safely", file=sys.stderr)
            return 1
        indented = "".join("  " + line if line.strip() else line for line in body.splitlines(keepends=True))
        args.instance.write_text(text.rstrip("\n") + "\n" + indented)
    print(f"{len(lists['transfer_functions'])} curves, {len(lists['magnet_excitations'])} excitations, "
          f"{len(lists['excitation_relations'])} relations")
    for n in notes:
        print("  note:", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
