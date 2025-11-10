"""
Power BI Desktop MCP Server using XMLA Endpoint
Connects to Power BI Desktop via Analysis Services using pythonnet
"""

import asyncio
import json
import re
import subprocess
from typing import Any, Optional
from mcp.server import Server
from mcp.types import Tool, TextContent
import mcp.server.stdio

# Use pythonnet to access .NET libraries
try:
    import clr
    clr.AddReference("System.Data")
    from System.Data import DataTable
    from System.Data.OleDb import OleDbConnection, OleDbCommand, OleDbDataAdapter
except ImportError:
    clr = None

class PowerBIXMLAServer:
    def __init__(self):
        self.server = Server("powerbi-xmla-server")
        self.connection = None
        self.connection_string = None
        self._setup_handlers()
    
    def _setup_handlers(self):
        """Setup MCP request handlers"""
        
        @self.server.list_tools()
        async def list_tools() -> list[Tool]:
            return [
                Tool(
                    name="get_powerbi_models",
                    description="Get all Power BI models (datasets) in the active report",
                    inputSchema={
                        "type": "object",
                        "properties": {},
                    }
                ),
                Tool(
                    name="get_model_tables",
                    description="Get all tables in a Power BI model",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "model_name": {
                                "type": "string",
                                "description": "Name of the model (optional, uses active if not specified)"
                            }
                        },
                    }
                ),
                Tool(
                    name="get_table_columns",
                    description="Get columns from a specific table in Power BI",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "table_name": {
                                "type": "string",
                                "description": "Name of the table"
                            }
                        },
                        "required": ["table_name"]
                    }
                ),
                Tool(
                    name="execute_dax_query",
                    description="Execute a DAX query against Power BI model",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "dax_query": {
                                "type": "string",
                                "description": "DAX query to execute"
                            },
                            "max_rows": {
                                "type": "integer",
                                "description": "Maximum number of rows to return (default: 100)",
                                "default": 100
                            }
                        },
                        "required": ["dax_query"]
                    }
                ),
                Tool(
                    name="get_measures",
                    description="Get all measures from Power BI model",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "table_name": {
                                "type": "string",
                                "description": "Optional: filter by table name"
                            }
                        },
                    }
                ),
                Tool(
                    name="get_relationships",
                    description="Get all relationships in the Power BI model",
                    inputSchema={
                        "type": "object",
                        "properties": {},
                    }
                ),
                Tool(
                    name="get_report_pages",
                    description="Get all pages in the active Power BI report",
                    inputSchema={
                        "type": "object",
                        "properties": {},
                    }
                ),
                Tool(
                    name="get_page_visuals",
                    description="Get all visuals on a specific report page",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "page_name": {
                                "type": "string",
                                "description": "Name of the report page"
                            }
                        },
                        "required": ["page_name"]
                    }
                ),
            ]
        
        @self.server.call_tool()
        async def call_tool(name: str, arguments: Any) -> list[TextContent]:
            try:
                if name == "get_powerbi_models":
                    result = await self._get_models()
                elif name == "get_model_tables":
                    result = await self._get_tables(arguments.get("model_name"))
                elif name == "get_table_columns":
                    result = await self._get_columns(arguments["table_name"])
                elif name == "execute_dax_query":
                    result = await self._execute_dax(
                        arguments["dax_query"],
                        arguments.get("max_rows", 100)
                    )
                elif name == "get_measures":
                    result = await self._get_measures(arguments.get("table_name"))
                elif name == "get_relationships":
                    result = await self._get_relationships()
                elif name == "get_report_pages":
                    result = await self._get_pages()
                elif name == "get_page_visuals":
                    result = await self._get_visuals(arguments["page_name"])
                else:
                    result = {"error": f"Unknown tool: {name}"}
                
                return [TextContent(
                    type="text",
                    text=json.dumps(result, indent=2)
                )]
                
            except Exception as e:
                return [TextContent(
                    type="text",
                    text=json.dumps({"error": str(e)}, indent=2)
                )]
    
    def _find_powerbi_port(self) -> Optional[int]:
        """Find the local Analysis Services port used by Power BI Desktop"""
        try:
            # First, find the PID of msmdsrv.exe
            task_result = subprocess.run(
                ['tasklist', '/FI', 'IMAGENAME eq msmdsrv.exe', '/FO', 'CSV', '/NH'],
                capture_output=True,
                text=True,
                timeout=5
            )
            
            if 'msmdsrv.exe' not in task_result.stdout.lower():
                return None
            
            # Extract PID from CSV output
            # Format: "msmdsrv.exe","PID","Console","Session","Memory"
            import csv
            import io
            reader = csv.reader(io.StringIO(task_result.stdout))
            msmdsrv_pid = None
            for row in reader:
                if row and 'msmdsrv.exe' in row[0].lower():
                    msmdsrv_pid = row[1].strip()
                    break
            
            if not msmdsrv_pid:
                return None
            
            # Now find the port for this PID
            netstat_result = subprocess.run(
                ['netstat', '-ano'], 
                capture_output=True, 
                text=True,
                timeout=5
            )
            
            # Look for TCP connections on localhost with this PID
            for line in netstat_result.stdout.split('\n'):
                if 'LISTENING' in line and '127.0.0.1' in line and msmdsrv_pid in line:
                    # Extract port number
                    match = re.search(r'127\.0\.0\.1:(\d+)', line)
                    if match:
                        port = int(match.group(1))
                        return port
        except Exception as e:
            pass
        
        return None
    
    def _get_connection_string(self) -> str:
        """Get connection string for Power BI XMLA endpoint"""
        if not clr:
            raise Exception(
                "pythonnet not installed. Install with: pip install pythonnet\n"
            )
        
        # Find the Power BI port
        port = self._find_powerbi_port()
        if not port:
            raise Exception(
                "Could not find Power BI Desktop Analysis Services port. "
                "Ensure Power BI Desktop is running with a report open."
            )
        
        # Build connection string for MSOLAP provider
        connection_string = (
            f"Provider=MSOLAP;"
            f"Data Source=localhost:{port};"
            f"Integrated Security=SSPI;"
        )
        
        return connection_string
    
    def _execute_query(self, query: str) -> list:
        """Execute a DMV or DAX query and return results"""
        connection_string = self._get_connection_string()
        
        try:
            # Create connection
            conn = OleDbConnection(connection_string)
            conn.Open()
            
            # Create command
            cmd = OleDbCommand(query, conn)
            
            # Execute and get results
            adapter = OleDbDataAdapter(cmd)
            dt = DataTable()
            adapter.Fill(dt)
            
            # Convert DataTable to list of dicts
            results = []
            for row in dt.Rows:
                row_dict = {}
                for col in dt.Columns:
                    value = row[col.ColumnName]
                    # Convert .NET types to Python types
                    if value is not None and hasattr(value, 'ToString'):
                        row_dict[col.ColumnName] = str(value)
                    else:
                        row_dict[col.ColumnName] = value
                results.append(row_dict)
            
            conn.Close()
            return results
            
        except Exception as e:
            raise Exception(f"Query execution failed: {str(e)}")
    
    async def _get_models(self):
        """Get all models in active report"""
        try:
            # Query DMV for database info
            query = "SELECT * FROM $SYSTEM.DBSCHEMA_CATALOGS"
            results = self._execute_query(query)
            
            if results:
                catalog = results[0]
                return {
                    "model_name": catalog.get('CATALOG_NAME', 'Model'),
                    "description": catalog.get('DESCRIPTION', ''),
                    "status": "connected",
                    "port": self._find_powerbi_port()
                }
            
            return {"error": "No catalog found"}
        except Exception as e:
            return {"error": f"Could not retrieve models: {str(e)}"}
    
    async def _get_tables(self, model_name=None):
        """Get all tables in the model"""
        try:
            # Query DMV for tables
            query = "SELECT * FROM $SYSTEM.TMSCHEMA_TABLES"
            results = self._execute_query(query)
            
            tables = []
            for table in results:
                is_hidden = str(table.get('IsHidden', 'False')).lower() == 'true'
                if not is_hidden:
                    tables.append({
                        "name": table.get('Name', ''),
                        "type": table.get('Type', ''),
                        "is_hidden": is_hidden,
                        "description": table.get('Description', '')
                    })
            
            return {"tables": tables, "count": len(tables)}
        except Exception as e:
            return {"error": f"Could not retrieve tables: {str(e)}"}
    
    async def _get_columns(self, table_name):
        """Get columns from a specific table"""
        try:
            # Query DMV for columns - escape single quotes
            escaped_table = table_name.replace("'", "''")
            query = f"SELECT * FROM $SYSTEM.TMSCHEMA_COLUMNS WHERE [TableName] = '{escaped_table}'"
            results = self._execute_query(query)
            
            columns = []
            for col in results:
                is_hidden = str(col.get('IsHidden', 'False')).lower() == 'true'
                columns.append({
                    "name": col.get('Name', ''),
                    "data_type": col.get('DataType', 'Unknown'),
                    "is_hidden": is_hidden,
                    "description": col.get('Description', ''),
                    "source_column": col.get('SourceColumn', '')
                })
            
            return {
                "table": table_name,
                "columns": columns,
                "count": len(columns)
            }
        except Exception as e:
            return {"error": f"Could not retrieve columns: {str(e)}"}
    
    async def _execute_dax(self, dax_query, max_rows=100):
        """Execute DAX query"""
        try:
            # Add EVALUATE if not present
            query = dax_query.strip()
            if not query.upper().startswith('EVALUATE'):
                query = f"EVALUATE {query}"
            
            results = self._execute_query(query)
            
            # Limit rows
            limited_results = results[:max_rows]
            
            return {
                "query": query,
                "rows_returned": len(limited_results),
                "total_rows": len(results),
                "data": limited_results
            }
        except Exception as e:
            return {"error": f"Could not execute DAX: {str(e)}"}
    
    async def _get_measures(self, table_name=None):
        """Get all measures"""
        try:
            query = "SELECT * FROM $SYSTEM.TMSCHEMA_MEASURES"
            results = self._execute_query(query)
            
            measures = []
            for measure in results:
                if not table_name or measure.get('TableName') == table_name:
                    is_hidden = str(measure.get('IsHidden', 'False')).lower() == 'true'
                    measures.append({
                        "name": measure.get('Name', ''),
                        "table": measure.get('TableName', ''),
                        "expression": measure.get('Expression', ''),
                        "description": measure.get('Description', ''),
                        "is_hidden": is_hidden
                    })
            
            return {"measures": measures, "count": len(measures)}
        except Exception as e:
            return {"error": f"Could not retrieve measures: {str(e)}"}
    
    async def _get_relationships(self):
        """Get all relationships"""
        try:
            query = "SELECT * FROM $SYSTEM.TMSCHEMA_RELATIONSHIPS"
            results = self._execute_query(query)
            
            relationships = []
            for rel in results:
                is_active = str(rel.get('IsActive', 'True')).lower() == 'true'
                relationships.append({
                    "name": rel.get('Name', ''),
                    "from_table": rel.get('FromTableName', ''),
                    "from_column": rel.get('FromColumnName', ''),
                    "to_table": rel.get('ToTableName', ''),
                    "to_column": rel.get('ToColumnName', ''),
                    "cross_filtering": rel.get('CrossFilteringBehavior', ''),
                    "is_active": is_active
                })
            
            return {"relationships": relationships, "count": len(relationships)}
        except Exception as e:
            return {"error": f"Could not retrieve relationships: {str(e)}"}
    
    async def _get_pages(self):
        """Get all report pages - Note: Not available via XMLA, requires COM"""
        return {
            "message": "Report pages are not available via XMLA endpoint",
            "suggestion": "This requires Power BI COM interface or REST API"
        }
    
    async def _get_visuals(self, page_name):
        """Get visuals from a page - Note: Not available via XMLA, requires COM"""
        return {
            "message": "Report visuals are not available via XMLA endpoint",
            "suggestion": "This requires Power BI COM interface or REST API"
        }
    
    async def run(self):
        """Run the MCP server"""
        async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
            await self.server.run(
                read_stream,
                write_stream,
                self.server.create_initialization_options()
            )

async def main():
    server = PowerBIXMLAServer()
    await server.run()

if __name__ == "__main__":
    asyncio.run(main())