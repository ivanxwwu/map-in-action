#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
MCP MySQL 服务器

提供 MySQL 数据库查询功能，支持多环境（test, uat, staging, live）和多数据库配置。

工具：
1. execute_mysql_query: 执行 MySQL 查询语句

Author: FlyAIBox
Date: 2025.05.03
"""

from typing import Any, Dict, List, Optional, Union
import asyncio
import json
import os
from pathlib import Path
from mcp.server.fastmcp import FastMCP
from dotenv import load_dotenv
import pymysql
from pymysql import Error as PyMySQLError
from pymysql.cursors import DictCursor

# 加载 .env 文件中的环境变量
dotenv_path = Path(__file__).resolve().parents[1] / '.env'
load_dotenv(dotenv_path)

# 初始化 FastMCP 服务器
mcp = FastMCP("mysql")

# 配置文件路径
CONFIG_FILE = Path(__file__).resolve().parent / "mysql_config.json"

def load_database_config() -> Dict[str, Any]:
    """
    加载数据库配置文件
    
    返回:
        数据库配置字典
    """
    if not CONFIG_FILE.exists():
        raise FileNotFoundError(
            f"配置文件不存在: {CONFIG_FILE}\n"
            f"请创建配置文件或复制示例文件: {CONFIG_FILE.parent / 'mysql_config.sample.json'}"
        )
    
    with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
        config = json.load(f)
    
    return config

def get_database_connection_info(env: str, db_name: str) -> Dict[str, str]:
    """
    根据环境名称和数据库名称获取数据库连接信息
    
    如果找不到指定的数据库配置，会尝试使用该环境的 default 配置。
    
    参数:
        env: 环境名称 (test, uat, staging, live)
        db_name: 数据库名称
        
    返回:
        包含 host, user, password, database 的字典
        
    抛出:
        ValueError: 如果环境不存在，或者既找不到指定数据库也找不到 default 配置
    """
    config = load_database_config()
    
    # 验证环境是否存在
    if env not in config:
        available_envs = list(config.keys())
        raise ValueError(
            f"环境 '{env}' 不存在。可用环境: {', '.join(available_envs)}"
        )
    
    env_config = config[env]
    
    # 尝试获取指定数据库的配置
    if db_name in env_config:
        db_config = env_config[db_name]
    elif 'default' in env_config:
        # 如果找不到指定数据库，使用 default 配置
        db_config = env_config['default']
    else:
        # 既找不到指定数据库，也没有 default 配置
        available_dbs = [k for k in env_config.keys() if k != 'default']
        raise ValueError(
            f"数据库 '{db_name}' 在环境 '{env}' 中不存在，且该环境没有 'default' 配置。可用数据库: {', '.join(available_dbs)}"
        )
    
    # 验证必需的配置项
    required_fields = ['host', 'user', 'password']
    missing_fields = [field for field in required_fields if field not in db_config]
    
    if missing_fields:
        raise ValueError(
            f"数据库配置缺少必需字段: {', '.join(missing_fields)}"
        )
    
    return {
        'host': db_config['host'],
        'user': db_config['user'],
        'password': db_config['password'],
        'database': db_name,  # 始终使用传入的 db_name，即使使用的是 default 配置
        'port': db_config.get('port', 3306),
        'charset': db_config.get('charset', 'utf8mb4')
    }

def execute_query_sync(connection_info: Dict[str, Any], sql: str) -> Dict[str, Any]:
    """
    同步执行 MySQL 查询（在线程池中运行以避免阻塞）
    
    参数:
        connection_info: 数据库连接信息
        sql: SQL 查询语句
        
    返回:
        包含查询结果的字典
    """
    connection = None
    try:
        # 建立数据库连接
        connection = pymysql.connect(
            host=connection_info['host'],
            port=connection_info['port'],
            user=connection_info['user'],
            password=connection_info['password'],
            database=connection_info['database'],
            charset=connection_info['charset'],
            cursorclass=DictCursor,
            connect_timeout=10,
            read_timeout=30,
            write_timeout=30
        )
        
        with connection.cursor() as cursor:
            # 执行查询
            cursor.execute(sql)
            
            # 判断是查询还是更新操作
            if sql.strip().upper().startswith('SELECT'):
                # 查询操作，返回结果
                results = cursor.fetchall()
                # 将结果转换为列表（DictCursor 返回的是字典列表）
                result_list = [dict(row) for row in results]
                return {
                    'success': True,
                    'type': 'query',
                    'row_count': len(result_list),
                    'data': result_list
                }
            else:
                # 更新操作（INSERT, UPDATE, DELETE 等）
                connection.commit()
                affected_rows = cursor.rowcount
                return {
                    'success': True,
                    'type': 'update',
                    'affected_rows': affected_rows,
                    'message': f'操作成功，影响 {affected_rows} 行'
                }
                
    except PyMySQLError as e:
        return {
            'success': False,
            'error': f'MySQL 错误: {str(e)}',
            'error_code': e.args[0] if e.args else None
        }
    except Exception as e:
        return {
            'success': False,
            'error': f'执行错误: {str(e)}'
        }
    finally:
        if connection:
            connection.close()

@mcp.tool()
async def execute_mysql_query(
    env: str,
    db_name: str,
    sql: str
) -> str:
    """
    执行 MySQL 查询语句
    
    参数:
        env: 环境名称，可选值: test, uat, staging, live
        db_name: 数据库名称
        sql: 要执行的 SQL 语句（支持 SELECT, INSERT, UPDATE, DELETE 等）
        
    返回:
        格式化的查询结果字符串
        
    示例:
        - 查询: env="test", db_name="user_db", sql="SELECT * FROM users LIMIT 10"
        - 更新: env="test", db_name="user_db", sql="UPDATE users SET status=1 WHERE id=1"
    """
    try:
        # 验证环境参数
        valid_envs = ['test', 'uat', 'staging', 'live']
        if env.lower() not in valid_envs:
            return f"错误: 环境参数 '{env}' 无效。有效值: {', '.join(valid_envs)}"
        
        env = env.lower()
        
        # 获取数据库连接信息
        connection_info = get_database_connection_info(env, db_name)
        
        # 在线程池中执行同步的数据库操作
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            execute_query_sync,
            connection_info,
            sql
        )
        
        # 格式化返回结果
        if result['success']:
            if result['type'] == 'query':
                # 查询结果
                row_count = result['row_count']
                data = result['data']
                
                if row_count == 0:
                    return f"查询成功，但未返回任何数据。\nSQL: {sql}"
                
                # 格式化输出
                output = f"查询成功，返回 {row_count} 行数据：\n\n"
                
                # 显示表头
                if data:
                    headers = list(data[0].keys())
                    output += "列名: " + " | ".join(headers) + "\n"
                    output += "-" * 80 + "\n"
                    
                    # 显示数据（限制显示前 100 行，避免输出过长）
                    max_display_rows = 100
                    for i, row in enumerate(data[:max_display_rows]):
                        values = [str(row.get(h, '')) for h in headers]
                        output += f"行 {i+1}: " + " | ".join(values) + "\n"
                    
                    if row_count > max_display_rows:
                        output += f"\n... (还有 {row_count - max_display_rows} 行未显示)\n"
                
                output += f"\nSQL: {sql}"
                return output
            else:
                # 更新操作结果
                return f"{result['message']}\nSQL: {sql}"
        else:
            # 错误信息
            error_msg = result.get('error', '未知错误')
            error_code = result.get('error_code')
            if error_code:
                return f"执行失败: {error_msg} (错误代码: {error_code})\nSQL: {sql}"
            else:
                return f"执行失败: {error_msg}\nSQL: {sql}"
                
    except ValueError as e:
        return f"配置错误: {str(e)}"
    except FileNotFoundError as e:
        return f"配置文件错误: {str(e)}"
    except Exception as e:
        return f"执行错误: {str(e)}\nSQL: {sql}"

if __name__ == "__main__":
    # 从环境变量读取传输模式，默认为 sse
    transport_mode = os.getenv("MCP_TRANSPORT", "sse").lower()
    
    if transport_mode == "sse":
        # SSE 模式：远程访问
        host = os.getenv("MCP_SERVER_HOST", "0.0.0.0")
        port = int(os.getenv("MCP_SERVER_PORT", "18766"))
        
        # 配置服务器设置
        mcp.settings.host = host
        mcp.settings.port = port
        
        print("=" * 60)
        print("正在启动 MCP MySQL 服务器（远程访问版本 - SSE 模式）...")
        print("=" * 60)
        print(f"服务器地址: http://{host}:{port}/sse")
        print(f"配置文件路径: {CONFIG_FILE}")
        print("提供工具: execute_mysql_query")
        print("支持环境: test, uat, staging, live")
        print("使用 Ctrl+C 停止服务器")
        print("=" * 60)
        
        # 初始化并运行服务器（使用 SSE 传输模式支持远程访问）
        mcp.run(transport='sse')
    else:
        # stdio 模式：用于 mcp dev 调试
        print("=" * 60)
        print("正在启动 MCP MySQL 服务器（本地调试版本 - stdio 模式）...")
        print("=" * 60)
        print(f"配置文件路径: {CONFIG_FILE}")
        print("提供工具: execute_mysql_query")
        print("支持环境: test, uat, staging, live")
        print("使用 Ctrl+C 停止服务器")
        print("=" * 60)
        
        # 初始化并运行服务器（使用 stdio 传输模式用于调试）
        mcp.run(transport='stdio')

