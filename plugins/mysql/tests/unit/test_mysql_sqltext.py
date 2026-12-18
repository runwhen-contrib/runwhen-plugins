from mysql_base.sqltext import normalize


def test_literals_go_comments_stay():
    sql = ("UPDATE t SET a = 'x', b = 42, c = x'1f8b' WHERE id IN (1, 2) /* INC0845511 batch 'INC-1' */")
    assert normalize(sql) == "UPDATE t SET a = ?, b = ?, c = ? WHERE id IN (?, ?) /* INC0845511 batch 'INC-1' */"


def test_identifiers_with_digits_and_cut():
    assert normalize("SELECT `col1` FROM t2 WHERE v = 'it''s'") == "SELECT `col1` FROM t2 WHERE v = ?"
    assert normalize(None) is None
    assert len(normalize("SELECT " + "a, " * 1000 + "b")) == 1024
