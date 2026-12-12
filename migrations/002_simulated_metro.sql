INSERT INTO routes (code, name, color, simulated) VALUES
    ('PUR','Purple Line','#7e61bc',true), ('GRN','Green Line','#38a081',true);

INSERT INTO stations (code, name, x, y) VALUES
    ('MYS','Mysuru Road',8,49), ('SEE','Deepanjali Nagar',17,49),
    ('ATT','Attiguppe',26,49), ('VIJ','Vijayanagar',35,49), ('MAG','Magadi Road',44,49),
    ('KSR','KSR City Railway Station',52,49), ('MAJ','Nadaprabhu Kempegowda Station, Majestic',60,49),
    ('VIS','Sir M. Visvesvaraya Station',68,49), ('VID','Dr. B.R. Ambedkar Station, Vidhana Soudha',76,49),
    ('CUB','Cubbon Park',84,49), ('MGR','M.G. Road',93,49),
    ('SRP','Srirampura',60,10), ('KUV','Kuvempu Road',60,20), ('SMP','Sampige Road',60,32),
    ('CKP','Chickpete',60,63), ('KRM','Krishna Rajendra Market',60,76), ('NAT','National College',60,90);

-- Bidirectional schematic subset. Minutes are configurable example estimates.
INSERT INTO route_edges (route_code, from_code, to_code, minutes)
SELECT route, a, b, mins
FROM (VALUES ('PUR','MYS','SEE',3), ('PUR','SEE','ATT',2), ('PUR','ATT','VIJ',2),
    ('PUR','VIJ','MAG',3), ('PUR','MAG','KSR',3), ('PUR','KSR','MAJ',2),
    ('PUR','MAJ','VIS',2), ('PUR','VIS','VID',2), ('PUR','VID','CUB',2), ('PUR','CUB','MGR',3),
    ('GRN','KUV','SRP',2), ('GRN','SRP','SMP',3), ('GRN','SMP','MAJ',3),
    ('GRN','MAJ','CKP',3), ('GRN','CKP','KRM',2), ('GRN','KRM','NAT',3)) v(route,a,b,mins)
UNION ALL
SELECT route, b, a, mins
FROM (VALUES ('PUR','MYS','SEE',3), ('PUR','SEE','ATT',2), ('PUR','ATT','VIJ',2),
    ('PUR','VIJ','MAG',3), ('PUR','MAG','KSR',3), ('PUR','KSR','MAJ',2),
    ('PUR','MAJ','VIS',2), ('PUR','VIS','VID',2), ('PUR','VID','CUB',2), ('PUR','CUB','MGR',3),
    ('GRN','KUV','SRP',2), ('GRN','SRP','SMP',3), ('GRN','SMP','MAJ',3),
    ('GRN','MAJ','CKP',3), ('GRN','CKP','KRM',2), ('GRN','KRM','NAT',3)) v(route,a,b,mins);
