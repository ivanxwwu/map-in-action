#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
MCP 日志查询服务器

提供日志平台查询功能，支持 PQL (Pipeline Query Language) 查询语法。

工具：
1. search_logs: 执行日志查询

Author: FlyAIBox
Date: 2025.05.03
"""

from typing import Any, Dict, List, Optional, Union
import asyncio
import json
import os
from pathlib import Path
from datetime import datetime, timedelta
from mcp.server.fastmcp import FastMCP
from dotenv import load_dotenv
import httpx

# 加载 .env 文件中的环境变量
dotenv_path = Path(__file__).resolve().parents[1] / '.env'
load_dotenv(dotenv_path)

# 初始化 FastMCP 服务器
mcp = FastMCP("log")

# 配置文件路径
CONFIG_FILE = Path(__file__).resolve().parent / "log_config.json"

# 默认 API 配置
DEFAULT_API_BASE = "https://log.test.shopee.io"
DEFAULT_API_TOKEN = "lgu_62L8tlPjhq89Uvy2kocUnlypj35S7SNqdOP7"

def load_log_config() -> Dict[str, Any]:
    """
    加载日志平台配置文件
    
    返回:
        日志平台配置字典
    """
    if not CONFIG_FILE.exists():
        # 如果配置文件不存在，使用默认配置（向后兼容）
        return {
            "api_base": os.getenv("LOG_API_BASE", DEFAULT_API_BASE),
            "api_token": os.getenv("LOG_API_TOKEN", DEFAULT_API_TOKEN),
            "default_portal": "log.test.shopee.io"
        }
    
    with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
        config = json.load(f)
    
    return config

def group_applications_by_config(applications: List[str], env: str) -> Dict[str, Dict[str, Any]]:
    """
    根据应用名和环境将应用分组（支付应用 vs 其他应用）
    
    参数:
        applications: 应用名称列表
        env: 环境名称 (test, uat, staging, live)
        
    返回:
        字典，key 为组标识（'payment' 或 'default'），value 包含：
        {
            'applications': [应用列表],
            'portal': portal地址,
            'token': token
        }
    """
    config = load_log_config()
    env = env.lower()
    
    # 检查是否是新格式的配置文件
    if "environments" not in config:
        # 旧格式，所有应用使用默认配置
        if env == "live":
            portal = "https://log.shopee.io/"
            token = "xxx"
        else:
            portal = "log.test.shopee.io"
            token = "xxx"
        return {
            'default': {
                'applications': applications,
                'portal': portal,
                'token': token
            }
        }
    
    # 新格式配置文件
    if env not in config["environments"]:
        raise ValueError(f"环境 '{env}' 不存在。可用环境: {', '.join(list(config['environments'].keys()))}")
    
    env_config = config["environments"][env]
    
    # 获取支付应用列表
    payment_apps = env_config.get("payment_apps", {}).get("applications", [])
    
    # 分组应用
    payment_apps_list = []
    default_apps_list = []
    
    for app in applications:
        if app in payment_apps:
            payment_apps_list.append(app)
        else:
            default_apps_list.append(app)
    
    groups = {}
    
    # 支付应用组
    if payment_apps_list:
        payment_config = env_config.get("payment_apps", {})
        portal = payment_config.get("portal", "")
        token = payment_config.get("token", "")
        if not portal or not token:
            raise ValueError(f"支付应用配置不完整（环境: {env}）")
        groups['payment'] = {
            'applications': payment_apps_list,
            'portal': portal,
            'token': token
        }
    
    # 默认应用组
    if default_apps_list:
        default_config = env_config.get("default", {})
        portal = default_config.get("portal", "")
        token = default_config.get("token", "")
        if not portal or not token:
            raise ValueError(f"默认配置不完整（环境: {env}）")
        groups['default'] = {
            'applications': default_apps_list,
            'portal': portal,
            'token': token
        }
    
    return groups

def get_portal_and_token_by_app_and_env(applications: List[str], env: str) -> tuple[str, str]:
    """
    根据应用名和环境获取对应的 portal 和 token（向后兼容函数）
    
    参数:
        applications: 应用名称列表
        env: 环境名称 (test, uat, staging, live)
        
    返回:
        (portal, token) 元组
    """
    groups = group_applications_by_config(applications, env)
    
    # 如果只有一个组，返回该组的配置
    if len(groups) == 1:
        group = list(groups.values())[0]
        return (group['portal'], group['token'])
    
    # 如果有多个组，优先返回支付应用的配置（向后兼容）
    if 'payment' in groups:
        group = groups['payment']
        return (group['portal'], group['token'])
    else:
        group = groups['default']
        return (group['portal'], group['token'])

def build_api_url(portal: str) -> str:
    """
    构建 API URL
    
    参数:
        portal: 日志平台地址（可能包含协议，也可能不包含）
    
    返回:
        完整的 API URL
    """
    # 如果 portal 已经包含协议，直接使用
    if portal.startswith("http://") or portal.startswith("https://"):
        # 移除末尾的斜杠（如果有）
        portal = portal.rstrip("/")
        # 如果已经包含路径，直接返回
        if "/openapi/v3/search" in portal:
            return portal
        # 否则拼接路径
        return f"{portal}/openapi/v3/search"
    else:
        # 使用 portal 构建完整 URL
        return f"https://{portal}/openapi/v3/search"

def parse_time_input(time_input: Union[str, int]) -> int:
    """
    解析时间输入，支持 RFC3339 字符串或 Unix 时间戳（毫秒）
    
    参数:
        time_input: 时间字符串或时间戳
        
    返回:
        Unix 时间戳（毫秒）
    """
    if isinstance(time_input, int):
        return time_input
    
    if isinstance(time_input, str):
        # 尝试解析为时间戳
        try:
            return int(time_input)
        except ValueError:
            pass
        
        # 尝试解析为 RFC3339 格式
        try:
            # 支持多种 RFC3339 格式
            for fmt in [
                "%Y-%m-%dT%H:%M:%S.%f%z",
                "%Y-%m-%dT%H:%M:%S%z",
                "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%dT%H:%M:%S"
            ]:
                try:
                    dt = datetime.strptime(time_input, fmt)
                    # 转换为时间戳（毫秒）
                    return int(dt.timestamp() * 1000)
                except ValueError:
                    continue
        except Exception:
            pass
    
    raise ValueError(f"无法解析时间格式: {time_input}")

def ensure_env_in_query(query: str, env: str) -> str:
    """
    确保查询语句中包含环境过滤条件
    
    参数:
        query: 原始查询语句
        env: 环境名称
        
    返回:
        包含环境过滤的查询语句
    """
    env_filter = f"@env={env.lower()}"
    
    # 检查是否已包含环境过滤
    if f"@env={env.lower()}" in query.lower() or f"@env={env}" in query.lower():
        return query
    
    # 如果没有环境过滤，添加它
    if query.strip():
        return f"{query} AND {env_filter}"
    else:
        return env_filter

def search_logs_sync(
    applications: List[str],
    start_time: Union[str, int],
    end_time: Union[str, int],
    query: str,
    env: str,
    portal: Optional[str] = None,
    token: Optional[str] = None
) -> Dict[str, Any]:
    """
    同步执行日志查询（使用 Log Search v3 API）
    
    参数:
        applications: 应用名称列表
        start_time: 开始时间
        end_time: 结束时间
        query: PQL 查询语句
        env: 环境名称 (test, uat, staging, live)
        portal: 日志平台地址（可选，如果不提供则根据应用和环境自动选择）
        token: API Token（可选，如果不提供则根据应用和环境自动选择）
        
    返回:
        包含查询结果的字典
    """
    try:
        # 根据应用名和环境获取 portal 和 token
        if portal is None or token is None:
            auto_portal, auto_token = get_portal_and_token_by_app_and_env(applications, env)
            portal = portal or auto_portal
            token = token or auto_token
        
        # 解析时间（转换为字符串，支持 RFC3339 或时间戳）
        if isinstance(start_time, int):
            start_ts_str = str(start_time)
        else:
            start_ts_str = str(parse_time_input(start_time))
        
        if isinstance(end_time, int):
            end_ts_str = str(end_time)
        else:
            end_ts_str = str(parse_time_input(end_time))
        
        # 构建 API URL
        api_url = build_api_url(portal)
        
        # 构建请求头（根据文档，使用 x-openapi-key）
        headers = {
            "x-openapi-key": token,
            "Content-Type": "application/json"
        }
        
        # 构建请求体（根据文档格式）
        payload = {
            "applications": applications,
            "start_time": start_ts_str,
            "end_time": end_ts_str,
            "query": query
        }
        
        # 发送 POST 请求，使用 stream 模式接收 SSE
        with httpx.Client(timeout=300.0) as client:  # 5分钟超时
            with client.stream("POST", api_url, json=payload, headers=headers) as response:
                if response.status_code != 200:
                    # 读取错误响应
                    error_text = ""
                    try:
                        for chunk in response.iter_text():
                            error_text += chunk
                            if len(error_text) > 500:
                                break
                    except:
                        pass
                    return {
                        'success': False,
                        'error': f'HTTP 错误 {response.status_code}: {error_text[:500]}',
                        'error_code': response.status_code
                    }
                
                # 处理 SSE 响应
                logs = []
                all_data = []
                event_type = None
                
                # 读取 SSE 流
                for line in response.iter_lines():
                    if not line:
                        continue
                    
                    # SSE 格式: event: message 或 event: error
                    if line.startswith("event:"):
                        event_type = line.split(":", 1)[1].strip()
                    elif line.startswith("data:"):
                        data_str = line.split(":", 1)[1].strip()
                        if data_str:
                            try:
                                data = json.loads(data_str)
                                all_data.append(data)
                                
                                # 如果是错误事件
                                if event_type == "error":
                                    return {
                                        'success': False,
                                        'error': data.get('message', '未知错误'),
                                        'error_code': data.get('status', 500)
                                    }
                                
                                # 如果是消息事件，提取日志
                                if event_type == "message":
                                    # 根据文档，result 可能包含日志数据
                                    if isinstance(data, dict):
                                        # 如果直接是日志对象
                                        if '@timestamp' in data or 'timestamp' in data:
                                            logs.append(data)
                                        # 如果包含 logs 字段
                                        elif 'logs' in data:
                                            if isinstance(data['logs'], list):
                                                logs.extend(data['logs'])
                                            else:
                                                logs.append(data)
                                        # 如果包含 result 字段
                                        elif 'result' in data:
                                            result = data['result']
                                            if isinstance(result, list):
                                                logs.extend(result)
                                            elif isinstance(result, dict) and 'logs' in result:
                                                if isinstance(result['logs'], list):
                                                    logs.extend(result['logs'])
                                                else:
                                                    logs.append(result)
                                            else:
                                                logs.append(result)
                                        else:
                                            # 其他格式，直接添加
                                            logs.append(data)
                                    elif isinstance(data, list):
                                        logs.extend(data)
                            except json.JSONDecodeError:
                                # 忽略无法解析的行
                                continue
            
            # 返回结果
            if logs:
                return {
                    'success': True,
                    'data': {'logs': logs},
                    'total': len(logs)
                }
            elif all_data:
                # 如果没有日志但有其他数据
                return {
                    'success': True,
                    'data': all_data[0] if len(all_data) == 1 else all_data
                }
            else:
                return {
                    'success': True,
                    'data': {'logs': []},
                    'message': '查询成功，但未返回任何日志'
                }
                
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            return {
                'success': False,
                'error': f'应用不存在或无法访问。请检查应用名称是否正确: {applications}',
                'error_code': 404
            }
        return {
            'success': False,
            'error': f'HTTP 错误 {e.response.status_code}: {e.response.text[:200] if hasattr(e.response, "text") else str(e)}',
            'error_code': e.response.status_code
        }
    except json.JSONDecodeError as e:
        return {
            'success': False,
            'error': f'响应解析错误: {str(e)}'
        }
    except Exception as e:
        return {
            'success': False,
            'error': f'执行错误: {str(e)}'
        }

@mcp.tool()
async def search_logs(
    applications: List[str],
    start_time: Union[str, int],
    end_time: Union[str, int],
    query: str,
    env: str = "test",
    portal: Optional[str] = None,
    cursor: Optional[str] = None
) -> str:
    """
    执行日志查询
    
    参数:
        applications: 应用名称列表（cmdb service name），格式为数组
        start_time: 开始时间，RFC3339 字符串或 Unix 时间戳（毫秒），例如: "2023-03-15T13:09:24.000+08:00" 或 1678864164000
        end_time: 结束时间，RFC3339 字符串或 Unix 时间戳（毫秒）
        query: PQL 查询语句（Pipeline Query Language）
        env: 环境名称，可选值: test, uat, staging, live（默认: test）
        portal: 日志平台地址，可选（默认根据环境自动选择）
        cursor: 分页游标，用于获取下一页日志（可选）
        
    返回:
        格式化的查询结果字符串
        
    示例:
        - 基本查询: applications=["app1"], start_time=1678864164000, end_time=1678867764000, query="error AND @env=test"
        - 带环境: applications=["app1"], start_time="2023-03-15T13:09:24+08:00", end_time="2023-03-15T14:09:24+08:00", query="error", env="test"
    """
    try:
        # 验证环境参数
        valid_envs = ['test', 'uat', 'staging', 'live']
        if env.lower() not in valid_envs:
            return f"错误: 环境参数 '{env}' 无效。有效值: {', '.join(valid_envs)}"
        
        env = env.lower()
        
        # 确保查询中包含环境过滤
        query = ensure_env_in_query(query, env)
        
        # 根据应用分组（支付应用 vs 其他应用）
        app_groups = group_applications_by_config(applications, env)
        
        # 如果只有一个组，直接调用
        if len(app_groups) == 1:
            group_key = list(app_groups.keys())[0]
            group = app_groups[group_key]
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None,
                search_logs_sync,
                group['applications'],
                start_time,
                end_time,
                query,
                env,
                group['portal'],
                group['token']
            )
        else:
            # 多个组，分别调用并合并结果
            loop = asyncio.get_event_loop()
            all_logs = []
            all_errors = []
            total_count = 0
            
            # 并发调用所有组
            tasks = []
            for group_key, group in app_groups.items():
                task = loop.run_in_executor(
                    None,
                    search_logs_sync,
                    group['applications'],
                    start_time,
                    end_time,
                    query,
                    env,
                    group['portal'],
                    group['token']
                )
                tasks.append((group_key, task))
            
            # 等待所有任务完成（并发执行）
            task_results = await asyncio.gather(*[task for _, task in tasks], return_exceptions=True)
            
            for (group_key, _), group_result in zip(tasks, task_results):
                if isinstance(group_result, Exception):
                    group_apps = app_groups[group_key]['applications']
                    all_errors.append(f"应用组 {group_key} ({', '.join(group_apps)}): 执行异常 - {str(group_result)}")
                elif group_result.get('success'):
                    group_logs = group_result.get('data', {}).get('logs', [])
                    if group_logs:
                        all_logs.extend(group_logs)
                        total_count += len(group_logs)
                else:
                    error_msg = group_result.get('error', '未知错误')
                    group_apps = app_groups[group_key]['applications']
                    all_errors.append(f"应用组 {group_key} ({', '.join(group_apps)}): {error_msg}")
            
            # 合并结果
            if all_logs:
                result = {
                    'success': True,
                    'data': {'logs': all_logs},
                    'total': total_count
                }
                if all_errors:
                    result['warnings'] = all_errors
            elif all_errors:
                result = {
                    'success': False,
                    'error': '所有查询都失败:\n' + '\n'.join(all_errors),
                    'error_code': 500
                }
            else:
                result = {
                    'success': True,
                    'data': {'logs': []},
                    'message': '查询成功，但未返回任何日志'
                }
        
        # 格式化返回结果
        if result['success']:
            data = result.get('data', {})
            logs = data.get('logs', [])
            next_cursor = result.get('next_cursor')
            
            if not logs:
                return f"查询成功，但未返回任何日志。\n应用: {', '.join(applications)}\n环境: {env}\n时间范围: {start_time} - {end_time}\n查询: {query}"
            
            # 格式化输出
            total_logs = result.get('total', len(logs))
            output = f"查询成功，返回 {total_logs} 条日志：\n"
            output += f"应用: {', '.join(applications)}\n"
            output += f"环境: {env}\n"
            output += f"时间范围: {start_time} - {end_time}\n"
            output += f"查询: {query}\n"
            
            # 如果有警告（部分应用组查询失败），显示警告
            if result.get('warnings'):
                output += f"\n⚠️  警告: {len(result['warnings'])} 个应用组查询失败:\n"
                for warning in result['warnings']:
                    output += f"  - {warning}\n"
            
            if next_cursor:
                output += f"分页游标: {next_cursor}\n"
            
            output += "\n" + "=" * 80 + "\n"
            
            # 显示日志（限制显示前 50 条，避免输出过长）
            max_display_logs = 50
            for i, log in enumerate(logs[:max_display_logs]): 
                output += f"\n--- 日志 {i+1} ---\n"
                
                # 提取关键字段
                timestamp = log.get('@timestamp', log.get('timestamp', 'N/A'))
                severity = log.get('@severity', log.get('severity', 'N/A'))
                message = log.get('@message', log.get('message', log.get('content', 'N/A')))
                host = log.get('@host', log.get('host', 'N/A'))
                service = log.get('@service', log.get('service', 'N/A'))
                
                output += f"时间: {timestamp}\n"
                output += f"级别: {severity}\n"
                output += f"服务: {service}\n"
                output += f"主机: {host}\n"
                output += f"消息: {message}\n"
                
                # 如果有其他字段，也显示
                other_fields = {k: v for k, v in log.items() 
                              if k not in ['@timestamp', 'timestamp', '@severity', 'severity', 
                                          '@message', 'message', 'content', '@host', 'host', 
                                          '@service', 'service']}
                if other_fields:
                    output += f"其他字段: {json.dumps(other_fields, ensure_ascii=False, indent=2)}\n"
            
            if len(logs) > max_display_logs:
                output += f"\n... (还有 {len(logs) - max_display_logs} 条日志未显示)\n"
            
            output += "\n" + "=" * 80 + "\n"
            output += f"查询: {query}"
            
            return output
        else:
            # 错误信息
            error_msg = result.get('error', '未知错误')
            error_code = result.get('error_code')
            if error_code:
                return f"执行失败: {error_msg} (错误代码: {error_code})\n应用: {', '.join(applications)}\n查询: {query}"
            else:
                return f"执行失败: {error_msg}\n应用: {', '.join(applications)}\n查询: {query}"
                
    except ValueError as e:
        return f"参数错误: {str(e)}"
    except Exception as e:
        return f"执行错误: {str(e)}\n应用: {', '.join(applications)}\n查询: {query}"

if __name__ == "__main__":
    # 从环境变量读取传输模式，默认为 sse
    transport_mode = os.getenv("MCP_TRANSPORT", "sse").lower()
    
    if transport_mode == "sse":
        # SSE 模式：远程访问
        host = os.getenv("MCP_SERVER_HOST", "0.0.0.0")
        port = int(os.getenv("MCP_SERVER_PORT", "18768"))
        
        # 配置服务器设置
        mcp.settings.host = host
        mcp.settings.port = port
        
        print("=" * 60)
        print("正在启动 MCP 日志查询服务器（远程访问版本 - SSE 模式）...")
        print("=" * 60)
        print(f"服务器地址: http://{host}:{port}/sse")
        print(f"配置文件路径: {CONFIG_FILE}")
        print("提供工具: search_logs")
        print("支持环境: test, uat, staging, live")
        print("使用 Ctrl+C 停止服务器")
        print("=" * 60)
        
        # 初始化并运行服务器（使用 SSE 传输模式支持远程访问）
        mcp.run(transport='sse')
    else:
        #stdio 模式：用于 mcp dev 调试
        print("=" * 60)
        print("正在启动 MCP 日志查询服务器（本地调试版本 - stdio 模式）...")
        print("=" * 60)
        print(f"配置文件路径: {CONFIG_FILE}")
        print("提供工具: search_logs")
        print("支持环境: test, uat, staging, live")
        print("使用 Ctrl+C 停止服务器")
        print("=" * 60)
    
    # 初始化并运行服务器（使用 stdio 传输模式用于调试）
    mcp.run(transport='stdio')

