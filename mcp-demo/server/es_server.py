#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
MCP Elasticsearch 服务器

提供 Elasticsearch 查询功能，支持多环境（test, uat, staging, live）和多索引配置。

工具：
1. execute_es_query: 执行 Elasticsearch 查询语句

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
from elasticsearch import Elasticsearch
from elasticsearch.exceptions import ElasticsearchException

# 加载 .env 文件中的环境变量
dotenv_path = Path(__file__).resolve().parents[1] / '.env'
load_dotenv(dotenv_path)

# 初始化 FastMCP 服务器
mcp = FastMCP("elasticsearch")

# 配置文件路径
CONFIG_FILE = Path(__file__).resolve().parent / "es_config.json"

def load_es_config() -> Dict[str, Any]:
    """
    加载 Elasticsearch 配置文件
    
    返回:
        ES 配置字典
    """
    if not CONFIG_FILE.exists():
        raise FileNotFoundError(
            f"配置文件不存在: {CONFIG_FILE}\n"
            f"请创建配置文件或复制示例文件: {CONFIG_FILE.parent / 'es_config.sample.json'}"
        )
    
    with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
        config = json.load(f)
    
    return config

def get_es_connection_info(env: str) -> Dict[str, str]:
    """
    根据环境名称获取 Elasticsearch 连接信息
    
    如果找不到指定环境的配置，会尝试使用 default 配置。
    
    参数:
        env: 环境名称 (test, uat, staging, live)
        
    返回:
        包含 hosts, http_auth, use_ssl, verify_certs 等的字典
        
    抛出:
        ValueError: 如果环境不存在，或者既找不到指定环境也找不到 default 配置
    """
    config = load_es_config()
    
    # 验证环境是否存在
    if env not in config:
        available_envs = list(config.keys())
        raise ValueError(
            f"环境 '{env}' 不存在。可用环境: {', '.join(available_envs)}"
        )
    
    env_config = config[env]
    
    # 验证必需的配置项
    required_fields = ['hosts']
    missing_fields = [field for field in required_fields if field not in env_config]
    
    if missing_fields:
        raise ValueError(
            f"ES 配置缺少必需字段: {', '.join(missing_fields)}"
        )
    
    return {
        'hosts': env_config['hosts'],
        'http_auth': env_config.get('http_auth'),  # (username, password) 元组或 None
        'use_ssl': env_config.get('use_ssl', False),
        'verify_certs': env_config.get('verify_certs', True),
        'ca_certs': env_config.get('ca_certs'),
        'timeout': env_config.get('timeout', 30)
    }

def execute_es_query_sync(connection_info: Dict[str, Any], index: str, query: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
    """
    同步执行 Elasticsearch 查询（在线程池中运行以避免阻塞）
    
    参数:
        connection_info: ES 连接信息
        index: 索引名称
        query: ES 查询语句（可以是 JSON 字符串或字典）
        
    返回:
        包含查询结果的字典
    """
    es_client = None
    try:
        # 构建连接参数
        es_params = {
            'hosts': connection_info['hosts'],
            'timeout': connection_info['timeout']
        }
        
        if connection_info.get('http_auth'):
            es_params['http_auth'] = connection_info['http_auth']
        
        if connection_info.get('use_ssl'):
            es_params['use_ssl'] = connection_info['use_ssl']
            es_params['verify_certs'] = connection_info.get('verify_certs', True)
            if connection_info.get('ca_certs'):
                es_params['ca_certs'] = connection_info['ca_certs']
        
        # 创建 ES 客户端
        es_client = Elasticsearch(**es_params)
        
        # 解析查询语句（如果是字符串，转换为字典）
        if isinstance(query, str):
            try:
                query_dict = json.loads(query)
            except json.JSONDecodeError as e:
                return {
                    'success': False,
                    'error': f'查询语句 JSON 格式错误: {str(e)}'
                }
        else:
            query_dict = query
        
        # 执行查询
        response = es_client.search(index=index, body=query_dict)
        
        # 提取结果
        hits = response.get('hits', {}).get('hits', [])
        total = response.get('hits', {}).get('total', {})
        
        # 处理 total 字段（ES 7.x+ 返回字典，ES 6.x 返回数字）
        if isinstance(total, dict):
            total_count = total.get('value', 0)
        else:
            total_count = total
        
        # 格式化结果
        results = []
        for hit in hits:
            result_item = {
                '_id': hit.get('_id'),
                '_score': hit.get('_score'),
                '_source': hit.get('_source', {})
            }
            results.append(result_item)
        
        return {
            'success': True,
            'total': total_count,
            'count': len(results),
            'data': results,
            'took': response.get('took', 0),
            'timed_out': response.get('timed_out', False)
        }
                
    except ElasticsearchException as e:
        return {
            'success': False,
            'error': f'Elasticsearch 错误: {str(e)}',
            'error_type': type(e).__name__
        }
    except Exception as e:
        return {
            'success': False,
            'error': f'执行错误: {str(e)}'
        }
    finally:
        # ES 客户端不需要显式关闭，但可以清理
        if es_client:
            try:
                es_client.close()
            except:
                pass

@mcp.tool()
async def execute_es_query(
    env: str,
    index: str,
    query: str
) -> str:
    """
    执行 Elasticsearch 查询语句
    
    参数:
        env: 环境名称，可选值: test, uat, staging, live
        index: Elasticsearch 索引名称
        query: ES 查询语句（JSON 格式字符串，支持完整的 ES Query DSL）
        
    返回:
        格式化的查询结果字符串
        
    示例:
        - 简单查询: env="test", index="user_index", query='{"query": {"match_all": {}}}'
        - 匹配查询: env="test", index="user_index", query='{"query": {"match": {"name": "张三"}}}'
        - 范围查询: env="test", index="user_index", query='{"query": {"range": {"age": {"gte": 18, "lte": 65}}}}'
    """
    try:
        # 验证环境参数
        valid_envs = ['test', 'uat', 'staging', 'live']
        if env.lower() not in valid_envs:
            return f"错误: 环境参数 '{env}' 无效。有效值: {', '.join(valid_envs)}"
        
        env = env.lower()
        
        # 获取 ES 连接信息
        connection_info = get_es_connection_info(env)
        
        # 在线程池中执行同步的 ES 查询操作
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            execute_es_query_sync,
            connection_info,
            index,
            query
        )
        
        # 格式化返回结果
        if result['success']:
            total = result['total']
            count = result['count']
            data = result['data']
            took = result['took']
            timed_out = result.get('timed_out', False)
            
            if count == 0:
                return f"查询成功，但未返回任何数据。\n索引: {index}\n总记录数: {total}\n耗时: {took}ms\n查询: {query}"
            
            # 格式化输出
            output = f"查询成功，返回 {count} 条数据（共 {total} 条）：\n"
            output += f"耗时: {took}ms\n"
            if timed_out:
                output += "⚠️ 查询超时\n"
            output += f"索引: {index}\n\n"
            
            # 显示数据（限制显示前 50 条，避免输出过长）
            max_display_items = 50
            for i, item in enumerate(data[:max_display_items]):
                output += f"--- 结果 {i+1} ---\n"
                output += f"ID: {item.get('_id', 'N/A')}\n"
                output += f"Score: {item.get('_score', 'N/A')}\n"
                output += f"Source: {json.dumps(item.get('_source', {}), ensure_ascii=False, indent=2)}\n"
                output += "\n"
            
            if count > max_display_items:
                output += f"... (还有 {count - max_display_items} 条未显示)\n"
            
            output += f"\n查询: {query}"
            return output
        else:
            # 错误信息
            error_msg = result.get('error', '未知错误')
            error_type = result.get('error_type', '')
            if error_type:
                return f"执行失败: {error_msg} (错误类型: {error_type})\n索引: {index}\n查询: {query}"
            else:
                return f"执行失败: {error_msg}\n索引: {index}\n查询: {query}"
                
    except ValueError as e:
        return f"配置错误: {str(e)}"
    except FileNotFoundError as e:
        return f"配置文件错误: {str(e)}"
    except Exception as e:
        return f"执行错误: {str(e)}\n索引: {index}\n查询: {query}"

if __name__ == "__main__":
    # 从环境变量读取传输模式，默认为 sse
    transport_mode = os.getenv("MCP_TRANSPORT", "sse").lower()
    
    if transport_mode == "sse":
        # SSE 模式：远程访问
        host = os.getenv("MCP_SERVER_HOST", "0.0.0.0")
        port = int(os.getenv("MCP_SERVER_PORT", "18767"))
        
        # 配置服务器设置
        mcp.settings.host = host
        mcp.settings.port = port
        
        print("=" * 60)
        print("正在启动 MCP Elasticsearch 服务器（远程访问版本 - SSE 模式）...")
        print("=" * 60)
        print(f"服务器地址: http://{host}:{port}/sse")
        print(f"配置文件路径: {CONFIG_FILE}")
        print("提供工具: execute_es_query")
        print("支持环境: test, uat, staging, live")
        print("使用 Ctrl+C 停止服务器")
        print("=" * 60)
        
        # 初始化并运行服务器（使用 SSE 传输模式支持远程访问）
        mcp.run(transport='sse')
    else:
        # stdio 模式：用于 mcp dev 调试
        print("=" * 60)
        print("正在启动 MCP Elasticsearch 服务器（本地调试版本 - stdio 模式）...")
        print("=" * 60)
        print(f"配置文件路径: {CONFIG_FILE}")
        print("提供工具: execute_es_query")
        print("支持环境: test, uat, staging, live")
        print("使用 Ctrl+C 停止服务器")
        print("=" * 60)
        
        # 初始化并运行服务器（使用 stdio 传输模式用于调试）
        mcp.run(transport='stdio')

