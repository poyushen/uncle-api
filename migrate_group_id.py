"""Add group IDs to an existing SQL Server database without changing group dates."""

import argparse
import sys

import pymssql

from db import build_connection


class MigrationError(Exception):
    pass


CHECK_SCHEMA = """
DECLARE @groups int = OBJECT_ID(N'dbo.T_旅行團', N'U');
DECLARE @members int = OBJECT_ID(N'dbo.T_旅行團客戶', N'U');

IF @groups IS NULL OR @members IS NULL
    THROW 51000, N'找不到 dbo.T_旅行團 或 dbo.T_旅行團客戶。', 1;

IF (SELECT COUNT(*) FROM sys.columns
    WHERE object_id IN (@groups, @members) AND name = N'出團日期'
      AND system_type_id = TYPE_ID(N'smalldatetime') AND is_nullable = 0) <> 2
   OR NOT EXISTS (SELECT 1 FROM sys.columns
    WHERE object_id = @members AND name = N'客戶ID'
      AND system_type_id = TYPE_ID(N'nvarchar') AND max_length BETWEEN 1 AND 896
      AND is_nullable = 0)
    THROW 51002, N'出團日期或客戶ID的定義與預期不同，請先檢查表結構。', 1;

IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = @groups AND is_identity = 1)
    THROW 51003, N'旅行團表已有 IDENTITY，請先檢查表結構。', 1;

IF EXISTS (
    SELECT 1
    FROM sys.indexes i
    JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
    JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
    WHERE i.object_id IN (@groups, @members) AND i.is_primary_key = 1 AND ic.key_ordinal > 0
    GROUP BY i.object_id, i.index_id
    HAVING COUNT(*) <> CASE WHEN i.object_id = @groups THEN 1 ELSE 2 END
        OR COUNT(*) <> SUM(CASE
            WHEN c.name = N'出團日期' OR (i.object_id = @members AND c.name = N'客戶ID')
            THEN 1 ELSE 0 END)
)
    THROW 51011, N'既有旅行團或團員主鍵與支援的欄位組合不同，請先檢查表結構。', 1;

IF EXISTS (
    SELECT 1 FROM sys.indexes i
    JOIN sys.foreign_keys fk
      ON fk.referenced_object_id = i.object_id AND fk.key_index_id = i.index_id
    WHERE i.object_id IN (@groups, @members) AND i.is_primary_key = 1
)
    THROW 51012, N'有外鍵引用既有主鍵，請先由 DBA 處理相依關係。', 1;

IF EXISTS (
    SELECT 1
    FROM sys.indexes i
    JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
    JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
    WHERE i.object_id IN (@groups, @members) AND i.is_unique = 1
      AND i.is_primary_key = 0 AND ic.key_ordinal > 0
    GROUP BY i.object_id, i.index_id
    HAVING COUNT(*) = SUM(CASE
        WHEN c.name = N'出團日期' OR (i.object_id = @members AND c.name = N'客戶ID')
        THEN 1 ELSE 0 END)
)
    THROW 51004, N'既有唯一索引會限制同日多團，請先由 DBA 檢查。', 1;

IF EXISTS (SELECT 1 FROM sys.triggers WHERE parent_id = @members AND is_disabled = 0)
    THROW 51005, N'團員表有啟用中的觸發程序，請先由 DBA 確認回填的副作用。', 1;

SELECT CASE WHEN k.parent_object_id = @groups THEN N'T_旅行團' ELSE N'T_旅行團客戶' END,
    QUOTENAME(k.name), i.type_desc
FROM sys.key_constraints k
JOIN sys.indexes i ON i.object_id = k.parent_object_id AND i.index_id = k.unique_index_id
WHERE k.parent_object_id IN (@groups, @members) AND k.type = 'PK';
"""

CHECK_MIGRATED = """
DECLARE @groups int = OBJECT_ID(N'dbo.T_旅行團', N'U');
DECLARE @members int = OBJECT_ID(N'dbo.T_旅行團客戶', N'U');

IF @groups IS NULL OR @members IS NULL
    THROW 51000, N'找不到 dbo.T_旅行團 或 dbo.T_旅行團客戶。', 1;

IF NOT EXISTS (
    SELECT 1 FROM sys.columns WHERE object_id IN (@groups, @members) AND name = N'團ID'
)
BEGIN
    SELECT CAST(0 AS bit);
    RETURN;
END;

IF (SELECT COUNT(*) FROM sys.columns
    WHERE name = N'團ID' AND system_type_id = TYPE_ID(N'bigint') AND is_nullable = 0
      AND ((object_id = @groups AND is_identity = 1) OR (object_id = @members AND is_identity = 0))
) <> 2
OR (
    SELECT COUNT(*)
    FROM sys.key_constraints k
    JOIN sys.indexes i ON i.object_id = k.parent_object_id AND i.index_id = k.unique_index_id
    WHERE i.is_disabled = 0 AND (
        (k.parent_object_id = @groups AND k.type = 'PK' AND k.name = N'PK_T_旅行團_團ID')
        OR (k.parent_object_id = @members AND (
            (k.type = 'UQ' AND k.name = N'UQ_T_旅行團客戶_團ID_客戶ID')
            OR (k.type = 'PK' AND k.name = N'PK_T_旅行團客戶_團ID_客戶ID')
        ))
    )
) <> 2
OR NOT EXISTS (
    SELECT 1 FROM sys.foreign_keys
    WHERE name = N'FK_T_旅行團客戶_團ID'
      AND parent_object_id = @members AND referenced_object_id = @groups
      AND is_disabled = 0 AND is_not_trusted = 0
)
    THROW 51001, N'團ID 遷移不完整，請檢查兩張表的欄位及約束；未執行修改。', 1;

SELECT CAST(1 AS bit);
"""

LOCK_MIGRATION = """
DECLARE @status int;
EXEC @status = sys.sp_getapplock
    @Resource = N'uncle.migrate_group_id', @LockMode = N'Exclusive',
    @LockOwner = N'Transaction', @LockTimeout = 10000;
IF @status < 0
    THROW 51010, N'無法取得遷移鎖，請稍後重試。', 1;
"""

CHECK_ROWS = """
IF EXISTS (
    SELECT 1 FROM dbo.[T_旅行團] GROUP BY CAST([出團日期] AS date) HAVING COUNT_BIG(*) > 1
)
    THROW 51006, N'原資料已有同日多團，無法只用日期回填團ID。', 1;

IF EXISTS (
    SELECT 1 FROM dbo.[T_旅行團客戶] m
    WHERE NOT EXISTS (SELECT 1 FROM dbo.[T_旅行團] g WHERE g.[出團日期] = m.[出團日期])
)
    THROW 51007, N'有團員找不到對應的出團日期，請先修正原資料。', 1;

IF EXISTS (
    SELECT 1 FROM dbo.[T_旅行團客戶]
    GROUP BY [出團日期], [客戶ID] HAVING COUNT_BIG(*) > 1
)
    THROW 51008, N'有同團重複的客戶ID，請先修正原資料。', 1;
"""

ADD_COLUMNS = """
ALTER TABLE dbo.[T_旅行團] ADD [團ID] bigint IDENTITY(1,1) NOT NULL;
ALTER TABLE dbo.[T_旅行團客戶] ADD [團ID] bigint NULL;
"""

BACKFILL = """
UPDATE m SET m.[團ID] = g.[團ID]
FROM dbo.[T_旅行團客戶] m
JOIN dbo.[T_旅行團] g ON g.[出團日期] = m.[出團日期];

IF EXISTS (
    SELECT 1 FROM dbo.[T_旅行團客戶] m
    WHERE NOT EXISTS (
        SELECT 1 FROM dbo.[T_旅行團] g
        WHERE g.[團ID] = m.[團ID] AND g.[出團日期] = m.[出團日期]
    )
)
    THROW 51009, N'團員回填後驗證失敗。', 1;
"""

ADD_CONSTRAINTS = """
ALTER TABLE dbo.[T_旅行團]
    ADD CONSTRAINT [PK_T_旅行團_團ID] PRIMARY KEY {group_index_type} ([團ID]);
ALTER TABLE dbo.[T_旅行團客戶]
    ADD CONSTRAINT [{member_key_name}] {member_key_type} {member_index_type} ([團ID], [客戶ID]);
ALTER TABLE dbo.[T_旅行團客戶] WITH CHECK
    ADD CONSTRAINT [FK_T_旅行團客戶_團ID] FOREIGN KEY ([團ID]) REFERENCES dbo.[T_旅行團] ([團ID]);
"""


def migrate(database: str, *, apply: bool) -> tuple[int, int] | None:
    with build_connection("master") as connection:
        try:
            with connection.cursor() as cursor:
                quoted_database = "[" + database.replace("]", "]]") + "]"
                cursor.execute(f"USE {quoted_database}")
                cursor.execute("SELECT DB_NAME()")
                if cursor.fetchone() != (database,):
                    raise MigrationError("目前連線中的資料庫與指定的名稱不同，已停止。")

                cursor.execute("SET XACT_ABORT ON; SET LOCK_TIMEOUT 10000;")
                if apply:
                    cursor.execute(LOCK_MIGRATION)
                cursor.execute(CHECK_MIGRATED)
                if cursor.fetchone() == (True,):
                    connection.rollback()
                    return None
                lock = " WITH (TABLOCKX, HOLDLOCK)" if apply else ""
                counts = []
                for table in ("T_旅行團", "T_旅行團客戶"):
                    cursor.execute(f"SELECT COUNT_BIG(*) FROM dbo.[{table}]{lock}")
                    (count,) = cursor.fetchone()
                    counts.append(count)

                cursor.execute(CHECK_SCHEMA)
                legacy_keys = {
                    table: (quoted_name, index_type)
                    for table, quoted_name, index_type in cursor.fetchall()
                }
                cursor.execute(CHECK_ROWS)
                if apply:
                    cursor.execute(ADD_COLUMNS)
                    # A separate batch compiles against the newly added columns.
                    cursor.execute(BACKFILL)
                    cursor.execute("ALTER TABLE dbo.[T_旅行團客戶] ALTER COLUMN [團ID] bigint NOT NULL")
                    for table, (quoted_name, _) in legacy_keys.items():
                        cursor.execute(f"ALTER TABLE dbo.[{table}] DROP CONSTRAINT {quoted_name}")

                    has_member_key = "T_旅行團客戶" in legacy_keys
                    cursor.execute(ADD_CONSTRAINTS.format(
                        group_index_type=legacy_keys.get("T_旅行團", ("", "NONCLUSTERED"))[1],
                        member_key_name=(
                            "PK_T_旅行團客戶_團ID_客戶ID" if has_member_key
                            else "UQ_T_旅行團客戶_團ID_客戶ID"
                        ),
                        member_key_type="PRIMARY KEY" if has_member_key else "UNIQUE",
                        member_index_type=legacy_keys.get("T_旅行團客戶", ("", "NONCLUSTERED"))[1],
                    ))

            if apply:
                connection.commit()
            else:
                connection.rollback()
        except (pymssql.Error, MigrationError):
            connection.rollback()
            raise

    return counts[0], counts[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="目標資料庫的完整名稱。")
    parser.add_argument("--apply", action="store_true", help="執行遷移；預設只預檢。")
    parser.add_argument("--confirm-database", help="執行遷移時，必須再次輸入目標資料庫名稱。")
    args = parser.parse_args()
    if not args.database.strip() or len(args.database) > 128 or "\0" in args.database:
        parser.error("請提供有效的資料庫名稱。")
    if args.database.casefold() in {"master", "model", "msdb", "tempdb"}:
        parser.error("不能指定 SQL Server 系統資料庫。")
    if args.apply and args.confirm_database != args.database:
        parser.error("--apply 需要 --confirm-database，且兩個資料庫名稱必須完全相同。")

    try:
        counts = migrate(args.database, apply=args.apply)
    except (pymssql.Error, MigrationError) as error:
        detail = error.args[-1] if error.args else str(error)
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", errors="replace")
        print(f"{args.database}：遷移未完成。{detail}", file=sys.stderr)
        return 1

    if counts is None:
        print(f"{args.database}：團ID 已完整遷移，跳過，未寫入資料庫。")
        return 0

    groups, members = counts
    action = "遷移已完成" if args.apply else "預檢通過，未寫入資料庫"
    print(f"{args.database}：{action}。旅行團 {groups} 筆，團員 {members} 筆。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
