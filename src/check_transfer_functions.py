#!/usr/bin/env python3
"""Check magnet transfer functions in a post-processed instance graph (current -> field -> K).

Run after `just gen-post <instance>` (or src/run_pipeline.py), on the *_rdf.ttl file:

    uv run python3 src/check_transfer_functions.py \\
        project/owl/narad_bta_instance_rdf.ttl --magnet QV1 --current 500

What it does, using only the graph (no YAML):
  1. Applies graph_init.cypher step 3 in rdflib: each reified relation node
     (rdf:subject / rdf:predicate / rdf:object) becomes a direct triple, which is
     what Neo4j holds after ingestion. The walk below therefore follows the same
     relationships an agent's Cypher query would.
  2. For every Magnet -has_excitation-> MagnetExcitation, walks to the curve, the
     input signals, and the field group, and checks that
       * there is exactly one curve;
       * the field target is the magnet's own MagneticMultipoleP group, and that
         group has a component of the curve's multipole_order;
       * each current setpoint/readback input is also bound to the same magnet
         (has_setpoint_signal / has_readback_signal);
       * the curve, read back from the graph, is monotonic over [input_min,
         input_max] when it says monotonic: true;
       * current -> field -> current round-trips (inversion by bisection) at the
         middle of the range.
     Magnets without a field target are reported as warnings, not failures.
  3. With --magnet and --current, prints field = polarity * scale_factor * f(I)
     and K = field / (L * Brho), Brho = pc_ref / c, using the magnet length and
     the instance's reference momentum. pc_ref is read as eV/c (PALS units; the
     BtA instance stores 2.16e9); use --pc-unit MeV for MeV/c.

Exit status 1 if any check fails.
"""

from __future__ import annotations

import argparse
import sys

import rdflib
from rdflib import RDF, URIRef

NS = "https://w3id.org/pals-config/"
C_LIGHT = 299_792_458.0  # m/s


def P(name: str) -> URIRef:
    return URIRef(NS + name)


def short(u) -> str:
    return "-" if u is None else str(u).replace("file:///", "")


def apply_step3(g: rdflib.Graph) -> int:
    """graph_init.cypher step 3: reified relation node -> direct relationship."""
    n = 0
    for r in set(g.subjects(RDF.predicate, None)):
        s, p, o = g.value(r, RDF.subject), g.value(r, RDF.predicate), g.value(r, RDF.object)
        if s is not None and p is not None and o is not None:
            g.add((s, p, o))
            n += 1
    return n


def read_curve(g: rdflib.Graph, tf) -> dict:
    """Read a transfer function's parameters back out of the graph."""
    val = lambda pred: g.value(tf, P(pred))
    kinds = {short(t).rsplit(":", 1)[-1].rsplit("/", 1)[-1] for t in g.objects(tf, RDF.type)}
    curve = {
        "id": short(tf),
        "kind": "PolynomialTransferFunction" if any("Polynomial" in k for k in kinds) else "TabulatedTransferFunction",
        "order": int(val("multipole_order")),
        "lo": float(val("input_min")),
        "hi": float(val("input_max")),
        "sign": str(val("sign_convention")),
        "monotonic": str(val("monotonic")).lower() == "true",
    }
    if curve["kind"] == "PolynomialTransferFunction":
        curve["terms"] = sorted((int(g.value(t, P("degree"))), float(g.value(t, P("coefficient"))))
                                for t in g.objects(tf, P("terms")))
    else:
        curve["points"] = sorted((float(g.value(p, P("current"))), float(g.value(p, P("field"))))
                                 for p in g.objects(tf, P("points")))
    return curve


def f_raw(curve: dict, i: float) -> float:
    if curve["kind"] == "PolynomialTransferFunction":
        return sum(c * i ** d for d, c in curve["terms"])
    pts = curve["points"]
    for (i0, b0), (i1, b1) in zip(pts, pts[1:]):
        if i0 <= i <= i1:
            return b0 + (i - i0) / (i1 - i0) * (b1 - b0)  # linear interpolation only
    raise ValueError(f"{curve['id']}: current {i} outside table")


def f(curve: dict, i: float) -> float:
    """Curve value with its sign convention and range check."""
    if curve["sign"].endswith("odd_extension") and i < 0:
        if -i > curve["hi"]:
            raise ValueError(f"{curve['id']}: |I| = {-i} above input_max")
        return f_raw(curve, 0.0) - (f_raw(curve, -i) - f_raw(curve, 0.0))
    if not curve["lo"] <= i <= curve["hi"]:
        raise ValueError(f"{curve['id']}: I = {i} outside [{curve['lo']}, {curve['hi']}]")
    return f_raw(curve, i)


def invert(curve: dict, target: float, tol: float = 1e-10) -> float:
    lo, hi = curve["lo"], curve["hi"]
    flo, fhi = f(curve, lo), f(curve, hi)
    if not min(flo, fhi) <= target <= max(flo, fhi):
        raise ValueError(f"{curve['id']}: field {target} outside curve range")
    up = fhi > flo
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if (f(curve, mid) < target) == up:
            lo = mid
        else:
            hi = mid
        if hi - lo < tol * max(1.0, abs(mid)):
            break
    return 0.5 * (lo + hi)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("rdf_ttl", help="post-processed instance graph (*_rdf.ttl)")
    ap.add_argument("--magnet", help="magnet id to evaluate (e.g. QV1)")
    ap.add_argument("--current", type=float, help="current in the curve's input unit (A)")
    ap.add_argument("--pc-unit", choices=["eV", "MeV"], default="eV", help="unit of pc_ref in the instance")
    args = ap.parse_args()

    g = rdflib.Graph().parse(args.rdf_ttl)
    n_rel = apply_step3(g)
    preds = ["has_excitation", "uses_transfer_function", "has_current_setpoint_input",
             "has_current_readback_input", "has_field_setpoint_input", "determines_field"]
    counts = {p: len(list(g.subject_objects(P(p)))) for p in preds}
    print(f"step 3: {n_rel} reified relations made direct")
    print("relationship counts: " + ", ".join(f"{p} {n}" for p, n in counts.items()))

    failures, warnings, curves = [], [], {}
    excitations = sorted(g.subject_objects(P("has_excitation")), key=lambda mx: short(mx[0]))
    for m, x in excitations:
        name = short(m)
        tfs = list(g.objects(x, P("uses_transfer_function")))
        if len(tfs) != 1:
            failures.append(f"{name}: {len(tfs)} curves (expected 1)")
            continue
        tf = tfs[0]
        curve = curves.setdefault(tf, read_curve(g, tf))
        fld = g.value(x, P("determines_field"))
        if fld is None:
            warnings.append(f"{name}: no determines_field target")
        elif fld != g.value(m, P("MagneticMultipoleP")):
            failures.append(f"{name}: field target {short(fld)} is not the magnet's own MagneticMultipoleP")
        else:
            orders = {int(g.value(c, P("order"))) for c in g.objects(fld, P("mag_components"))}
            if curve["order"] not in orders:
                failures.append(f"{name}: field group has orders {sorted(orders)}, curve sets order {curve['order']}")
        for inp, bound in (("has_current_setpoint_input", "has_setpoint_signal"),
                           ("has_current_readback_input", "has_readback_signal")):
            for sig in g.objects(x, P(inp)):
                if (m, P(bound), sig) not in g:
                    failures.append(f"{name}: {inp} {short(sig)} is not bound to the magnet by {bound}")
        if not any(g.objects(x, P("has_current_readback_input"))) and not any(g.objects(x, P("has_current_setpoint_input"))):
            warnings.append(f"{name}: no current input signal")

    for tf, curve in curves.items():
        lo = curve["lo"] if not curve["sign"].endswith("odd_extension") else -curve["hi"]
        xs = [lo + (curve["hi"] - lo) * k / 200 for k in range(201)]
        ys = [f(curve, i) for i in xs]
        if curve["monotonic"] and not all(b > a for a, b in zip(ys, ys[1:])):
            failures.append(f"{curve['id']}: monotonic: true but not increasing on [{lo}, {curve['hi']}]")
            continue
        i_mid = 0.5 * (curve["lo"] + curve["hi"]) or 0.5 * curve["hi"]
        back = invert(curve, f(curve, i_mid))
        if abs(back - i_mid) > 1e-6 * max(1.0, abs(i_mid)):
            failures.append(f"{curve['id']}: round trip {i_mid} A -> {back} A")

    print(f"excited magnets walked: {len(excitations)}; curves read back: {len(curves)}")
    for w in warnings:
        print("  warning:", w)
    for fl in failures:
        print("  FAIL:", fl)

    if args.magnet:
        m = URIRef(f"file:///{args.magnet}")
        x = g.value(m, P("has_excitation"))
        if x is None:
            print(f"{args.magnet}: no excitation in the graph")
            return 1
        tf = g.value(x, P("uses_transfer_function"))
        curve = curves.get(tf) or read_curve(g, tf)
        pol, scale = int(g.value(x, P("polarity"))), float(g.value(x, P("scale_factor")))
        comp = str(g.value(x, P("field_component")))
        print(f"{args.magnet}: curve {curve['id']} (order {curve['order']}), {comp}, polarity {pol:+d}, scale {scale}")
        print(f"  setpoint input {short(g.value(x, P('has_current_setpoint_input')))}, "
              f"readback input {short(g.value(x, P('has_current_readback_input')))}, "
              f"field target {short(g.value(x, P('determines_field')))}")
        if curve["kind"] == "PolynomialTransferFunction":
            print(f"  terms (degree, coefficient) from the graph: {curve['terms']}")
        if args.current is not None:
            fi = f(curve, args.current)
            field = pol * scale * fi
            print(f"  f({args.current:g} A) = {fi:.6g} ; {comp}{curve['order']} = {field:.6g} (T*m^(1-N))")
            lp = g.value(m, P("LongitudinalPlacementP"))
            length = float(g.value(lp, P("length"))) if lp is not None else None
            pcs = {float(v) for v in g.objects(None, P("pc_ref"))}
            if length and len(pcs) == 1:
                pc = pcs.pop() * (1e6 if args.pc_unit == "MeV" else 1.0)
                brho = pc / C_LIGHT
                print(f"  L = {length:.6g} m, pc_ref = {pc:.6g} eV/c, Brho = {brho:.6g} T*m, "
                      f"K{curve['order']} = {field / (length * brho):.6g} m^-{curve['order'] + 1}")
            else:
                print(f"  K not computed (length {length}, {len(pcs)} distinct pc_ref values)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
