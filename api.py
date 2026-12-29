import json
from datetime import datetime
from os import getenv
from pathlib import Path
from typing import Annotated, List

import pymssql
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from db import build_connection, exec_table, fetch_data, insert_data
from schema import (
    Currency, Group, GroupCreate, GroupDetails, GroupUser, GroupUserData, Location, User,
)

app = FastAPI()
build_directory = Path(getenv("UNCLE_BUILD_DIR", "build"))

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_headers=["*"],
    allow_methods=["*"],
    allow_origins=["*"],
)

with open("./num_cols.json", "r", encoding="utf-8") as f:
    NUM_COLS = json.load(f)


@app.get("/")
async def index():
    return FileResponse(build_directory / "index.html")


@app.get("/api/users/", tags=["user"])
def get_users() -> List[User]:
    """
    Get all users in T_客戶
    """

    sql = "SELECT * FROM dbo.T_客戶"
    df = fetch_data(sql)

    if df is None:
        raise HTTPException(status_code=404, detail="No User in DB.")

    output = []

    for i in df.index:
        output.append({k: df[k].iloc[i] for k in User.__fields__.keys()})

    return output


@app.get("/api/user/", tags=["user"])
def get_user_by_id(user_id: str) -> User:
    """
    Get user with [user_id] in T_客戶
    """

    sql = f"SELECT * FROM dbo.T_客戶 WHERE ID = '{user_id}'"
    df = fetch_data(sql)
    if df is None:
        raise HTTPException(
            status_code=404, detail=f"User with ID {user_id} not found."
        )

    output = {k: df[k].iloc[0] for k in User.__fields__.keys()}

    return output


@app.post("/api/user/", tags=["user"])
def create_user(user: User):
    """
    Create new user in T_客戶
    """

    user_id = user.__dict__["ID"]
    fetch_sql = f"SELECT * FROM dbo.T_客戶 WHERE ID = '{user_id}'"
    df = fetch_data(fetch_sql)
    if df is not None:
        raise HTTPException(
            status_code=404, detail=f"User with ID {user_id} already exists."
        )

    if user.__dict__["生日"] is None:
        user.__dict__["生日"] = "1900-01-01"

    cols = list(User.__fields__.keys())
    types = ",".join(["%d" if col in NUM_COLS["T_客戶"] else "%s" for col in cols])
    sql = f"""
        INSERT INTO dbo.T_客戶 ({", ".join(cols)}, add_time, add_user_id, update_time, update_user_id)
        values ({types}, %s, %d, %s, %d)
    """

    data = [user.__dict__[k] for k in User.__fields__.keys()]
    data.extend([datetime.now(), 6, datetime.now(), 6])

    insert_data(sql, data)


@app.delete("/api/user/", tags=["user"])
def delete_user(user_id: str):
    """
    Delete user with [user_id] in T_客戶
    """

    fetch_sql = f"SELECT * FROM dbo.T_客戶 WHERE ID = '{user_id}'"
    df = fetch_data(fetch_sql)
    if df is None:
        raise HTTPException(
            status_code=404, detail=f"User with ID {user_id} not found."
        )

    sql = f"DELETE FROM dbo.T_客戶 WHERE ID = '{user_id}'"

    exec_table(sql)


@app.put("/api/user/", tags=["user"])
def update_user(user_id: str, user: User):
    """
    Update user with [user_id] in T_客戶
    """

    if user_id != user.__dict__["ID"]:
        raise HTTPException(
            status_code=404,
            detail=f"User ID {user_id} and {user.__dict__['ID']} not matched.",
        )

    fetch_sql = f"SELECT * FROM dbo.T_客戶 WHERE ID = '{user_id}'"
    df = fetch_data(fetch_sql)
    if df is None:
        raise HTTPException(
            status_code=404, detail=f"User with ID {user_id} not found."
        )

    infos = []
    for k, v in user.__dict__.items():
        if v is None:
            infos.append(f"{k} = NULL")
        elif k in NUM_COLS["T_客戶"]:
            infos.append(f"{k} = {v}")
        else:
            infos.append(f"{k} = N'{v}'")

    sql = f"""
        UPDATE dbo.T_客戶
        SET {', '.join(infos)}, update_time = '{datetime.strftime(datetime.now(), '%Y-%m-%dT%H:%M:%S')}'
        WHERE ID = '{user_id}'
    """

    exec_table(sql)


GroupId = Annotated[int, Query(gt=0, le=9_223_372_036_854_775_807)]

GROUP_SELECT = """
    SELECT g.*, (SELECT COUNT(*) FROM dbo.[T_旅行團客戶] m WHERE m.[團ID] = g.[團ID]) AS [客戶總數]
    FROM dbo.[T_旅行團] g
"""


def require_group_date(cursor: pymssql.Cursor, group_id: int) -> datetime:
    cursor.execute("SELECT [出團日期] FROM dbo.[T_旅行團] WHERE [團ID] = %s", (group_id,))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="找不到旅行團。")
    return row[0]


def insert_group_user(
    cursor: pymssql.Cursor, group_id: int, departure: datetime, member: GroupUserData
) -> None:
    fields = member.model_dump(exclude_none=True)
    fields.update(團ID=group_id, 出團日期=departure)
    columns = ", ".join(f"[{key}]" for key in fields)
    placeholders = ", ".join(["%s"] * len(fields))
    cursor.execute(
        f"INSERT INTO dbo.[T_旅行團客戶] ({columns}) VALUES ({placeholders})",
        tuple(fields.values()),
    )


@app.get("/api/groups/", tags=["group"])
def get_groups() -> list[Group]:
    with build_connection() as connection, connection.cursor(as_dict=True) as cursor:
        cursor.execute(GROUP_SELECT + " ORDER BY g.[出團日期] DESC, g.[團ID] DESC")
        return [Group.model_validate(row) for row in cursor]


@app.get("/api/group/", tags=["group"])
def get_group(group_id: GroupId) -> Group:
    with build_connection() as connection, connection.cursor(as_dict=True) as cursor:
        cursor.execute(GROUP_SELECT + " WHERE g.[團ID] = %s", (group_id,))
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="找不到旅行團。")
        return Group.model_validate(row)


@app.post("/api/group/", tags=["group"], status_code=201)
def create_group(group: GroupCreate) -> dict[str, int]:
    fields = group.model_dump(exclude={"members"}, exclude_none=True)
    now = datetime.now()
    fields.update(add_time=now, add_user_id=6, update_time=now, update_user_id=6)
    columns = ", ".join(f"[{key}]" for key in fields)
    placeholders = ", ".join(["%s"] * len(fields))
    try:
        with build_connection() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""INSERT INTO dbo.[T_旅行團] ({columns})
                    OUTPUT INSERTED.[團ID], INSERTED.[出團日期]
                    VALUES ({placeholders})""",
                tuple(fields.values()),
            )
            group_id, departure = cursor.fetchone()
            for member in group.members:
                insert_group_user(cursor, group_id, departure, member)
            connection.commit()
    except pymssql.IntegrityError as error:
        if error.args[0] in (2601, 2627):
            raise HTTPException(status_code=409, detail="旅行團或團員資料重複。") from error
        raise
    return {"團ID": group_id}


@app.delete("/api/group/", tags=["group"])
def delete_group(group_id: GroupId) -> None:
    with build_connection() as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM dbo.[T_旅行團客戶] WHERE [團ID] = %s", (group_id,))
        cursor.execute("DELETE FROM dbo.[T_旅行團] WHERE [團ID] = %s", (group_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="找不到旅行團。")
        connection.commit()


@app.put("/api/group/", tags=["group"])
def update_group(group_id: GroupId, group: GroupDetails) -> None:
    fields = group.model_dump(exclude={"出團日期"}, exclude_none=True)
    fields["update_time"] = datetime.now()
    assignments = ", ".join(f"[{key}] = %s" for key in fields)
    with build_connection() as connection, connection.cursor() as cursor:
        if require_group_date(cursor, group_id).date() != group.出團日期.date():
            raise HTTPException(status_code=409, detail="不可修改既有旅行團的出團日期。")
        cursor.execute(
            f"UPDATE dbo.[T_旅行團] SET {assignments} WHERE [團ID] = %s",
            (*fields.values(), group_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="找不到旅行團。")
        connection.commit()


@app.get("/api/locations/", tags=["location"])
def get_locations() -> list:
    """
    Get all locations in T_地點
    """

    sql = "SELECT * FROM dbo.T_地點"
    df = fetch_data(sql)

    if df is None:
        raise HTTPException(status_code=404, detail="No Location in DB.")

    output = []
    for i in df.index:
        output.append(df["地點"].iloc[i])
        # output.append({k: df[k].iloc[i] for k in Location.__fields__.keys()})

    return output


@app.post("/api/location/", tags=["location"])
def create_location(location: Location):
    """
    Create new location in T_地點
    """

    loc = location.__dict__["地點"]
    fetch_sql = f"SELECT * FROM dbo.T_地點 WHERE 地點 = N'{loc}'"
    df = fetch_data(fetch_sql)
    if df is not None:
        raise HTTPException(status_code=404, detail=f"Location {loc} already exists.")

    sql = "INSERT INTO dbo.T_地點 (地點) values (%s)"
    data = [location.__dict__[k] for k in Location.__fields__.keys()]
    insert_data(sql, data)


@app.delete("/api/location/", tags=["location"])
def delete_location(loc: str):
    """
    Delete location [loc] in T_地點
    """

    fetch_sql = f"SELECT * FROM dbo.T_地點 WHERE 地點 = N'{loc}'"
    df = fetch_data(fetch_sql)
    if df is None:
        raise HTTPException(status_code=404, detail=f"Location {loc} not found.")

    sql = f"DELETE FROM dbo.T_地點 WHERE 地點 = N'{loc}'"

    exec_table(sql)


@app.put("/api/location/", tags=["location"])
def update_location(loc: str, location: Location):
    """
    Update location [loc] in T_地點
    """

    fetch_sql = f"SELECT * FROM dbo.T_地點 WHERE 地點 = N'{loc}'"
    df = fetch_data(fetch_sql)
    if df is None:
        raise HTTPException(status_code=404, detail=f"Location {loc} not found.")

    new_loc = location.__dict__["地點"]

    sql = f"""
        UPDATE dbo.T_地點
        SET 地點 = N'{new_loc}'
        WHERE 地點 = N'{loc}'
    """

    exec_table(sql)


@app.get("/api/currencies/", tags=["currency"])
def get_currencies() -> List[Currency]:
    """
    Get all currencies in T_貨幣
    """

    sql = "SELECT * FROM dbo.T_貨幣"
    df = fetch_data(sql)

    if df is None:
        raise HTTPException(status_code=404, detail="No Currency in DB.")

    output = []
    for i in df.index:
        output.append({k: df[k].iloc[i] for k in Currency.__fields__.keys()})

    return output


@app.get("/api/currency/", tags=["currency"])
def get_currency_by_name(currency_name: str) -> Currency:
    """
    Get currency with name [currency_name] in T_貨幣
    """

    sql = f"SELECT * FROM dbo.T_貨幣 WHERE 貨幣名稱 = N'{currency_name}'"
    df = fetch_data(sql)
    if df is None:
        raise HTTPException(
            status_code=404, detail=f"Currency with name {currency_name} not found"
        )

    output = {k: df[k].iloc[0] for k in Currency.__fields__.keys()}

    return output


@app.post("/api/currency/", tags=["currency"])
def create_currency(currency: Currency):
    """
    Create new currency in T_貨幣
    """

    currency_name = currency.__dict__["貨幣名稱"]
    fetch_sql = f"SELECT * FROM dbo.T_貨幣 WHERE 貨幣名稱 = N'{currency_name}'"
    df = fetch_data(fetch_sql)
    if df is not None:
        raise HTTPException(
            status_code=404,
            detail=f"Currency with name {currency_name} already exists.",
        )

    cols = list(Currency.__fields__.keys())
    types = ",".join(["%d" if col in NUM_COLS["T_貨幣"] else "%s" for col in cols])
    sql = f"""
        INSERT INTO dbo.T_貨幣 ({", ".join(cols)}, add_time, add_user_id, update_time, update_user_id)
        values ({types}, %s, %d, %s, %d)
    """

    data = [currency.__dict__[k] for k in Currency.__fields__.keys()]
    data.extend([datetime.now(), 6, datetime.now(), 6])
    insert_data(sql, data)


@app.delete("/api/currency/", tags=["currency"])
def delete_currency(currency_name: str):
    """
    Delete currency with name [currency_name] in T_貨幣
    """

    fetch_sql = f"SELECT * FROM dbo.T_貨幣 WHERE 貨幣名稱 = N'{currency_name}'"
    df = fetch_data(fetch_sql)
    if df is None:
        raise HTTPException(
            status_code=404,
            detail=f"Currency with name {currency_name} not found.",
        )

    sql = f"DELETE FROM dbo.T_貨幣 WHERE 貨幣名稱 = N'{currency_name}'"

    exec_table(sql)


@app.put("/api/currency/", tags=["currency"])
def update_currency(currency_name: str, currency: Currency):
    """
    Update currency with name [currency_name] in T_貨幣
    """

    fetch_sql = f"SELECT * FROM dbo.T_貨幣 WHERE 貨幣名稱 = N'{currency_name}'"
    df = fetch_data(fetch_sql)
    if df is None:
        raise HTTPException(
            status_code=404, detail=f"Currency with name {currency_name} not found."
        )

    infos = []
    for k, v in currency.__dict__.items():
        if v is None:
            infos.append(f"{k} = NULL")
        elif k in NUM_COLS["T_貨幣"]:
            infos.append(f"{k} = {v}")
        else:
            infos.append(f"{k} = N'{v}'")

    sql = f"""
        UPDATE dbo.T_貨幣
        SET {', '.join(infos)}, update_time = '{datetime.strftime(datetime.now(), '%Y-%m-%dT%H:%M:%S')}'
        WHERE 貨幣名稱 = N'{currency_name}'
    """

    exec_table(sql)


@app.get("/api/groupusers/", tags=["group user"])
def get_groupusers(group_id: GroupId) -> list[GroupUser]:
    with build_connection() as connection, connection.cursor(as_dict=True) as cursor:
        cursor.execute(
            "SELECT * FROM dbo.[T_旅行團客戶] WHERE [團ID] = %s ORDER BY [姓名], [客戶ID]",
            (group_id,),
        )
        members = [GroupUser.model_validate(row) for row in cursor]
        return sorted(members, key=lambda member: (member.姓名 is None, member.姓名 or ""))


@app.get("/api/groupuser/", tags=["group user"])
def get_groupuser(user_id: str, group_id: GroupId) -> GroupUser:
    with build_connection() as connection, connection.cursor(as_dict=True) as cursor:
        cursor.execute(
            "SELECT * FROM dbo.[T_旅行團客戶] WHERE [團ID] = %s AND [客戶ID] = %s",
            (group_id, user_id),
        )
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="找不到此團員。")
        return GroupUser.model_validate(row)


@app.post("/api/groupuser/", tags=["group user"], status_code=201)
def create_groupuser(group_id: GroupId, group_user: GroupUserData) -> None:
    try:
        with build_connection() as connection, connection.cursor() as cursor:
            departure = require_group_date(cursor, group_id)
            insert_group_user(cursor, group_id, departure, group_user)
            connection.commit()
    except pymssql.IntegrityError as error:
        if error.args[0] in (2601, 2627):
            raise HTTPException(status_code=409, detail="此客戶已在團內。") from error
        raise


@app.delete("/api/groupuser/", tags=["group user"])
def delete_groupuser(user_id: str, group_id: GroupId) -> None:
    with build_connection() as connection, connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM dbo.[T_旅行團客戶] WHERE [團ID] = %s AND [客戶ID] = %s",
            (group_id, user_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="找不到此團員。")
        connection.commit()


@app.put("/api/groupuser/", tags=["group user"])
def update_groupuser(user_id: str, group_id: GroupId, group_user: GroupUserData) -> None:
    if user_id != group_user.客戶ID:
        raise HTTPException(status_code=409, detail="客戶ID不相符。")
    fields = group_user.model_dump(exclude={"客戶ID"}, exclude_unset=True)
    with build_connection() as connection, connection.cursor() as cursor:
        if fields:
            assignments = ", ".join(f"[{key}] = %s" for key in fields)
            cursor.execute(
                f"""UPDATE dbo.[T_旅行團客戶] SET {assignments}
                    WHERE [團ID] = %s AND [客戶ID] = %s""",
                (*fields.values(), group_id, user_id),
            )
            found = cursor.rowcount != 0
        else:
            cursor.execute(
                "SELECT 1 FROM dbo.[T_旅行團客戶] WHERE [團ID] = %s AND [客戶ID] = %s",
                (group_id, user_id),
            )
            found = cursor.fetchone() is not None
        if not found:
            raise HTTPException(status_code=404, detail="找不到此團員。")
        connection.commit()


app.mount("/", StaticFiles(directory=build_directory, html=True), name="build")
