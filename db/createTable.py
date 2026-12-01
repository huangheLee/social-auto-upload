import sqlite3
from contextlib import closing
from pathlib import Path


def initialize_legacy_database(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        # 创建账号记录表
        connection.execute('''
        CREATE TABLE IF NOT EXISTS user_info (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            type INTEGER NOT NULL,
            filePath TEXT NOT NULL,  -- 存储文件路径
            userName TEXT NOT NULL,
            status INTEGER DEFAULT 0
        )
        ''')

        # 创建文件记录表
        connection.execute('''CREATE TABLE IF NOT EXISTS file_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT, -- 唯一标识每条记录
            filename TEXT NOT NULL,               -- 文件名
            filesize REAL,                     -- 文件大小（单位：MB）
            upload_time DATETIME DEFAULT CURRENT_TIMESTAMP, -- 上传时间，默认当前时间
            file_path TEXT                        -- 文件路径
        )
        ''')


if __name__ == "__main__":
    initialize_legacy_database(Path(__file__).with_name("database.db"))
    print("表创建成功")
