// Magnet transfer-function graph checks for the BtA instance (Neo4j, after graph_init.cypher).
//
// Load the graph with the standard stack, pointing it at the BtA files:
//   just gen-owl && just gen-post examples/narad_bta_instance.yaml
//   NEO4J_INSTANCE_TTL_PATH=./project/owl/narad_bta_instance_rdf.ttl \
//     docker compose up -d neo4j-kg neo4j-init
// Then run this file:
//   docker exec -i neo4j_kg cypher-shell -u "$NEO4J_USER" -p "$NEO4J_PASSWORD" \
//     < examples/benchmark_queries/bta_transfer_functions_v1.cypher
// cypher-shell exits 1 at the last query, which is meant to fail (see 5). Queries 8 and 9
// print nothing when the graph is consistent.
//
// Expected results are in the comment above each query. The same walk without Neo4j:
//   uv run python3 src/check_transfer_functions.py project/owl/narad_bta_instance_rdf.ttl --magnet QV1 --current 500
//
// Note on [0]: graph_init.cypher loads with handleMultival: 'ARRAY', so every literal property
// is a one-element list (x.polarity is [-1]). Arithmetic needs [0]; query 5 shows the failure
// without it. A multivalPropList limited to genuinely multivalued properties would remove this.

// 1. Relationship counts. Expected: determines_field 17, has_current_readback_input 22,
//    has_current_setpoint_input 22, has_excitation 22, uses_transfer_function 22.
MATCH ()-[r]->()
WHERE type(r) IN ['has_excitation', 'uses_transfer_function', 'has_current_setpoint_input',
                  'has_current_readback_input', 'has_field_setpoint_input', 'determines_field']
RETURN type(r) AS relationship, count(*) AS n ORDER BY relationship;

// 2. Node labels. Expected: MagnetExcitation 22, PolynomialTerm 16, PolynomialTransferFunction 4,
//    TransferFunction 0. The 0 is a known gap: only the concrete rdf:type becomes a label, so a
//    query on the abstract class (TransferFunction, Magnet, Node) silently finds nothing.
UNWIND ['MagnetExcitation', 'PolynomialTransferFunction', 'PolynomialTerm', 'TransferFunction'] AS label
CALL { WITH label MATCH (n) WHERE label IN labels(n) RETURN count(n) AS n }
RETURN label, n;

// 3. Full walk for one magnet: signal -> excitation -> curve -> field group.
//    Expected: QV1 | bta-qd1-ps:setpointS | bta-qd1-ps:currentM | tf_BtA_narrow_quad | [1] | ["BnL"] | [-1] | QV1/MagneticMultipoleP
MATCH (m {uri: 'QV1'})-[:has_excitation]->(x)
MATCH (x)-[:uses_transfer_function]->(tf), (x)-[:determines_field]->(fg)
OPTIONAL MATCH (x)-[:has_current_setpoint_input]->(sp)
OPTIONAL MATCH (x)-[:has_current_readback_input]->(rb)
RETURN m.uri AS magnet, sp.uri AS setpoint, rb.uri AS readback, tf.uri AS curve,
       tf.multipole_order AS order, x.field_component AS component, x.polarity AS polarity, fg.uri AS field_group;

// 4. Evaluate the curve in the graph: integrated gradient of QV1 at 500 A.
//    Expected: f = 5.31688 T, Bn1L = -5.31688 T (polarity -1, scale 1.0).
MATCH (m {uri: 'QV1'})-[:has_excitation]->(x)-[:uses_transfer_function]->(tf)-[:terms]->(t)
WITH x, sum(t.coefficient[0] * (500.0 ^ t.degree[0])) AS f
RETURN f, x.polarity[0] * x.scale_factor[0] * f AS Bn1L;

// 5. Same as 4 without [0]. Expected: error "Cannot raise `Double` to the power of `LongArray`"
//    (handleMultival ARRAY). cypher-shell stops at the first error, so this query is last in the file.

// 6. Which magnets share each curve. Expected:
//    tf_BtA_DV007       [DV007]          (Cypher string order is case-sensitive)
//    tf_BtA_broad_quad  [QH10, QH12, QH14, QH6, QH8, QV11, QV13, QV5, QV7, QV9]
//    tf_BtA_corrector   [DH127, DH158, DV030, DV120, DV181]
//    tf_BtA_narrow_quad [QH2A, QH2B, QH4, QV1, QV15, QV3]
MATCH (m)-[:has_excitation]->(x)-[:uses_transfer_function]->(tf)
WITH tf.uri AS curve, m.uri AS magnet ORDER BY magnet
RETURN curve, collect(magnet) AS magnets ORDER BY curve;

// 7. From a control-system signal to the field it determines.
//    Expected: bta-qd1-ps:currentM | QV1 | tf_BtA_narrow_quad | QV1/MagneticMultipoleP
MATCH (x)-[:has_current_readback_input]->(s {uri: 'bta-qd1-ps:currentM'})
MATCH (m)-[:has_excitation]->(x)-[:uses_transfer_function]->(tf)
OPTIONAL MATCH (x)-[:determines_field]->(fg)
RETURN s.uri AS signal, m.uri AS magnet, tf.uri AS curve, fg.uri AS field_group;

// 8. Consistency loop: every input signal of an excitation is bound to the same magnet.
//    Expected: no rows.
MATCH (m)-[:has_excitation]->(x)-[r:has_current_setpoint_input|has_current_readback_input]->(s)
WHERE NOT (m)-[:has_setpoint_signal|has_readback_signal]->(s)
RETURN m.uri AS magnet, type(r) AS input, s.uri AS signal;

// 9. Consistency loop: the field target is the magnet's own field group.
//    Expected: no rows.
MATCH (m)-[:has_excitation]->(x)-[:determines_field]->(fg)
WHERE NOT (m)-[:MagneticMultipoleP]->(fg)
RETURN m.uri AS magnet, fg.uri AS field_group;

// 10. Excited magnets with no field target. Expected: DH127, DH158, DV030, DV120, DV181
//     (zero-strength correctors that have no MagneticMultipoleP group in the instance).
MATCH (m)-[:has_excitation]->(x)
WHERE NOT (x)-[:determines_field]->()
RETURN m.uri AS magnet ORDER BY magnet;

// 5 (run last). Expected to fail under handleMultival ARRAY.
MATCH (m {uri: 'QV1'})-[:has_excitation]->(x)-[:uses_transfer_function]->(tf)-[:terms]->(t)
WITH x, sum(t.coefficient * (500.0 ^ t.degree)) AS f
RETURN x.polarity * x.scale_factor * f AS Bn1L_unindexed;
