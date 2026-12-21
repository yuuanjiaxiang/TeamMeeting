-- Keep locally edited fields. Copy only planned dates and version labels.
UPDATE rel_trunk AS t SET name=p.name FROM rel_trunk p
        WHERE t.org=:child AND t.inherit_from=:parent AND t.follow_name=1
        AND p.org=:parent AND p.code=t.code AND t.name<>p.name;
UPDATE rel_node AS n SET
            test_plan=CASE WHEN follow_test_plan THEN NULL ELSE test_plan END,
            pack_plan=CASE WHEN follow_pack_plan THEN NULL ELSE pack_plan END
        WHERE n.org=:child AND ((follow_test_plan AND test_plan IS NOT NULL)
            OR (follow_pack_plan AND pack_plan IS NOT NULL))
        AND n.trunk IN (SELECT code FROM rel_trunk WHERE org=:child AND inherit_from=:parent)
        AND NOT EXISTS (SELECT 1 FROM rel_node p WHERE p.org=:parent AND p.trunk=n.trunk AND p.code=n.code
            AND (p.test_plan IS NOT NULL OR p.pack_plan IS NOT NULL));
INSERT INTO rel_node(org,trunk,code,version,pack_plan,test_plan,
                                      follow_version,follow_pack_plan,follow_test_plan)
        SELECT :child,p.trunk,p.code,p.version,p.pack_plan,p.test_plan,1,1,1
        FROM rel_trunk t JOIN rel_node p ON p.org=t.inherit_from AND p.trunk=t.code
        WHERE t.org=:child AND t.inherit_from=:parent
          AND (p.test_plan IS NOT NULL OR p.pack_plan IS NOT NULL)
        ON CONFLICT(org,trunk,code) DO UPDATE SET
          version=CASE WHEN follow_version THEN excluded.version ELSE version END,
          pack_plan=CASE WHEN follow_pack_plan THEN excluded.pack_plan ELSE pack_plan END,
          test_plan=CASE WHEN follow_test_plan THEN excluded.test_plan ELSE test_plan END
        WHERE ((follow_version AND version<>excluded.version)
            OR (follow_pack_plan AND pack_plan IS NOT excluded.pack_plan)
            OR (follow_test_plan AND test_plan IS NOT excluded.test_plan));
