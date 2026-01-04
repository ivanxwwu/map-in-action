"""
# 集成 Ollama 的 MCP 客户端[LangChain版]
#更详细的使用方法请参考：https://github.com/langchain-ai/langchain-mcp-adapters

# 所需环境变量：
# OLLAMA_BASE_URL：Ollama API 基础 URL (默认：http://localhost:11434)
# OLLAMA_MODEL：Ollama 模型名称 (默认：qwen:7b)

Author: FlyAIBox
Date: 2025.05.04
"""
import asyncio
import logging
import os
import json
import re
from contextlib import AsyncExitStack
from typing import List, Optional, Dict, Any

from dotenv import load_dotenv
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.tools import load_mcp_tools
from langchain_ollama import ChatOllama
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


# 优先从环境变量加载API密钥等信息
load_dotenv()

class Configuration:
    """配置管理类，负责管理和验证环境变量"""
    
    def __init__(self) -> None:
        """初始化配置并加载环境变量"""
        self.load_env()
        self._validate_env()
        
    @staticmethod
    def load_env() -> None:
        """从.env文件加载环境变量"""
        load_dotenv()
        
    def _validate_env(self) -> None:
        """验证必需的环境变量是否存在（Ollama 通常不需要 API Key）"""
        # Ollama 本地运行通常不需要 API Key
        pass
    
    @property
    def base_url(self) -> str:
        """获取 Ollama API 基础 URL"""
        return os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    
    @property
    def model(self) -> str:
        """获取 Ollama 模型名称"""
        return os.getenv("OLLAMA_MODEL", "qwen:7b")

class MCPServer:
    """MCP 服务器管理类，处理服务器连接和工具执行"""
    def __init__(self, server_path: str) -> None:
        """
        初始化服务器管理器
        
        Args:
            server_path: 服务器脚本路径
        """
        self.server_path = server_path
        self.session: Optional[ClientSession] = None
        self.exit_stack = AsyncExitStack()
        self._cleanup_lock = asyncio.Lock()


    async def initialize(self) -> None:
        """初始化服务器连接，包含重试机制"""
        max_retries = 3
        retry_delay = 1.0
        
        for attempt in range(max_retries):
            try:
                if not os.path.exists(self.server_path):
                    raise FileNotFoundError(f"找不到服务器文件: {self.server_path}")
                
                server_params = StdioServerParameters(
                    command='python',
                    args=[self.server_path],
                    env=None
                )
                
                stdio_transport = await self.exit_stack.enter_async_context(
                    stdio_client(server_params)
                )
                stdio, write = stdio_transport
                
                self.session = await self.exit_stack.enter_async_context(
                    ClientSession(stdio, write)
                )
                await self.session.initialize()
                logger.info("成功连接到 MCP 服务器")
                break
                
            except Exception as e:
                logger.error(f"第 {attempt + 1}/{max_retries} 次尝试失败: {str(e)}")
                if attempt < max_retries - 1:
                    await asyncio.sleep(retry_delay)
                else:
                    raise

    async def list_tools(self) -> List[BaseTool]:
        """获取服务器提供的可用工具列表"""
        if not self.session:
            raise RuntimeError("服务器未初始化")
        # LangChain方式获取可用工具列表

        # 自动化的工具处理：
        # LangChain版本使用load_mcp_tools函数
        # 自动适配MCP工具，省去了工具格式转换的工作
        tools = await load_mcp_tools(self.session)
        logger.info(f"成功加载工具: {[tool.name for tool in tools]}")
        return tools


    async def cleanup(self) -> None:
        """清理服务器资源"""
        async with self._cleanup_lock:
            try:
                await self.exit_stack.aclose()
                self.session = None
                logger.info("服务器资源清理完成")
            except Exception as e:
                logger.error(f"清理过程中出错: {str(e)}")
    

class MCPClient:
    """MCP 客户端实现，集成了 Ollama API"""
    
    def __init__(self, config: Configuration) -> None:
        """
        初始化 MCP 客户端
        
        Args:
            config: 配置对象
        """
        self.config = config
        self.server: Optional[MCPServer] = None
        # 使用 LangChain 的 ChatOllama 客户端
        self.llm_client = ChatOllama(
            model=config.model,
            base_url=config.base_url,
            temperature=0.7
        )
        
    async def initialize(self) -> None:
        """初始化客户端并连接到服务器"""
        server_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "server",
            "weather_server.py"
        )
        self.server = MCPServer(server_path)
        await self.server.initialize()
        

    def _parse_tool_call_from_text(self, text: str, tools: List[BaseTool]) -> Optional[Dict[str, Any]]:
        """
        从模型返回的文本中解析工具调用（因为 qwen:7b 不支持原生工具调用）
        
        Args:
            text: 模型返回的文本
            tools: 可用工具列表
            
        Returns:
            工具调用信息字典，格式: {"tool_name": str, "arguments": dict} 或 None
        """
        # 方法1: 尝试从文本中提取 JSON 格式的工具调用
        json_patterns = [
            r'\{[^{}]*"tool"[^{}]*"arguments"[^{}]*\}',  # 标准格式
            r'\{"tool"\s*:\s*"[^"]+"\s*,\s*"arguments"\s*:\s*\{[^}]+\}\}',  # 更精确的格式
        ]
        
        for pattern in json_patterns:
            matches = re.findall(pattern, text, re.DOTALL)
            for match in matches:
                try:
                    parsed = json.loads(match)
                    if "tool" in parsed and "arguments" in parsed:
                        tool_name = parsed["tool"]
                        # 验证工具是否存在
                        if any(tool.name == tool_name for tool in tools):
                            return {
                                "tool_name": tool_name,
                                "arguments": parsed["arguments"]
                            }
                except json.JSONDecodeError:
                    continue
        
        # 方法2: 尝试提取代码块中的 JSON
        code_block_pattern = r'```(?:json)?\s*(\{.*?"tool".*?\})\s*```'
        matches = re.findall(code_block_pattern, text, re.DOTALL)
        for match in matches:
            try:
                parsed = json.loads(match)
                if "tool" in parsed and "arguments" in parsed:
                    tool_name = parsed["tool"]
                    if any(tool.name == tool_name for tool in tools):
                        return {
                            "tool_name": tool_name,
                            "arguments": parsed["arguments"]
                        }
            except json.JSONDecodeError:
                continue
        
        return None

    async def process_query(self, query: str):
        """
        处理用户查询，集成工具调用，支持多轮工具交互
        注意：qwen:7b 不支持原生工具调用，使用提示词引导的方式

        Args:
            query: 用户查询字符串

        Returns:
            处理后的响应结果
        """
        if not self.server:
            raise RuntimeError("客户端未初始化")

        # 获取工具列表
        tools = await self.server.list_tools()
        
        # 构建工具描述字符串
        tools_description = "\n".join([
            f"- {tool.name}: {tool.description}\n  参数: {json.dumps(tool.args_schema.schema() if hasattr(tool.args_schema, 'schema') else {}, ensure_ascii=False, indent=2)}"
            for tool in tools
        ])

        system_prompt = (
            "你是一个专门处理天气信息的助手。\n"
            "你可以使用以下工具来获取天气信息：\n"
            f"{tools_description}\n\n"
            "重要说明：\n"
            "1. 当用户询问天气信息时，你需要判断是否需要调用工具。\n"
            "2. 如果需要调用工具，请在回复中使用以下 JSON 格式：\n"
            '   {"tool": "工具名称", "arguments": {"参数名": "参数值"}}\n'
            "3. 如果不需要调用工具，直接回答用户的问题。\n"
            "4. 工具调用示例：\n"
            '   - 查询北京天气: {"tool": "get_daily_forecast", "arguments": {"city_id": "101010100"}}\n'
            '   - 查询北京预警: {"tool": "get_weather_warning", "arguments": {"city_id": "101010100"}}\n'
            "5. 北京的城市ID是 101010100，上海是 101020100。\n"
            "6. 如果用户只提供城市名称，使用对应的城市ID。\n"
        )

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=query)
        ]

        max_tool_turns = 5  # 设置最大工具调用回合数

        for turn in range(max_tool_turns):
            try:
                # 调用 LangChain ChatOllama
                response = await self.llm_client.ainvoke(messages)
                response_text = response.content if hasattr(response, 'content') else str(response)
                
                logger.info(f"模型回复 (回合 {turn + 1}): {response_text[:200]}...")
                
                # 尝试解析工具调用
                tool_call = self._parse_tool_call_from_text(response_text, tools)
                
                if tool_call:
                    # 发现工具调用，执行工具
                    tool_name = tool_call["tool_name"]
                    tool_args = tool_call["arguments"]
                    
                    logger.info(f"检测到工具调用: {tool_name}, 参数: {tool_args}")
                    
                    try:
                        # 执行工具（通过 MCP session）
                        result = await self.server.session.call_tool(tool_name, tool_args)
                        tool_result_text = result.content[0].text if result.content else str(result)
                        
                        logger.info(f"工具执行完成: {tool_name}")
                        
                        # 将工具结果添加到消息历史
                        messages.append(AIMessage(content=response_text))
                        messages.append(HumanMessage(
                            content=f"工具 {tool_name} 的执行结果：\n{tool_result_text}\n\n请根据这个结果回答用户的问题。"
                        ))
                        
                        # 继续下一轮，让模型根据工具结果生成最终回复
                        continue
                        
                    except Exception as tool_exec_error:
                        logger.error(f"工具执行失败 {tool_name}: {str(tool_exec_error)}")
                        # 将错误信息反馈给模型
                        messages.append(AIMessage(content=response_text))
                        messages.append(HumanMessage(
                            content=f"工具 {tool_name} 执行失败: {str(tool_exec_error)}\n请告诉用户发生了什么问题。"
                        ))
                        continue
                else:
                    # 没有工具调用，返回最终回复
                    print(f"\n助手: {response_text}")
                    return response_text

            except Exception as e:
                logger.error(f"处理查询时出错: {str(e)}")
                return f"处理您的查询时发生错误: {str(e)}"

        # 如果循环达到最大次数仍未得到最终回复
        logger.warning("达到最大工具调用回合数，未能获得最终回复")
        return "抱歉，处理您的请求时出现问题，未能获得最终结果。"
            

    async def chat_loop(self) -> None:
        """运行交互式聊天循环"""
        logger.info("开始聊天会话...")
        
        while True:
            try:
                query = input("\n请输入您的问题 (输入 'quit' 或 'exit' 退出): ").strip()
                
                if query.lower() in ['quit', 'exit']:
                    logger.info("结束聊天会话...")
                    break
                    
                await self.process_query(query)
                
                
            except KeyboardInterrupt:
                logger.info("\n收到键盘中断，结束会话...")
                break
            except Exception as e:
                logger.error(f"聊天循环中出错: {str(e)}")
                print(f"\n发生错误: {str(e)}")
                
    async def cleanup(self) -> None:
        """清理客户端资源"""
        if self.server:
            await self.server.cleanup()

async def main() -> None:
    """主程序入口"""
    try:
        config = Configuration()
        client = MCPClient(config)
        
        await client.initialize()
        await client.chat_loop()
        
    except Exception as e:
        logger.error(f"致命错误: {str(e)}")
        raise
        
    finally:
        if 'client' in locals():
            await client.cleanup()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("程序被用户终止")
    except Exception as e:
        logger.error(f"程序因错误终止: {str(e)}")
        raise

