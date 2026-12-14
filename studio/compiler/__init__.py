"""Hybrid Scratch + node-graph bidirectional YGOPro Lua compiler and verifier."""

from __future__ import annotations

from studio.compiler.blocks_builtin import BUILTIN_BLOCKS, BlockDefinition, BlockRegistry
from studio.compiler.graph_model import (
    EFFECT_CATEGORIES,
    OPT_MODES,
    PROGRAM_SCHEMA_VERSION,
    VALUE_NODE_KINDS,
    BranchNode,
    DataEdge,
    EffectGraph,
    ValueNode,
    VisualCardProgram,
    program_from_dict,
    program_to_dict,
    validate_program,
)
from studio.compiler.lua_codegen import compile_program_to_lua
from studio.compiler.lua_parser import (
    Token,
    parse_lua_to_program,
    tokenize_lua,
    validate_lua_syntax,
)
from studio.compiler.psct_translator import (
    blocks_to_psct,
    psct_to_blocks,
    sync_three_way,
)
from studio.compiler.verifier import verify_card_in_engine

__all__ = [
    "BUILTIN_BLOCKS",
    "BlockDefinition",
    "BlockRegistry",
    "BranchNode",
    "DataEdge",
    "EFFECT_CATEGORIES",
    "EffectGraph",
    "OPT_MODES",
    "PROGRAM_SCHEMA_VERSION",
    "Token",
    "VALUE_NODE_KINDS",
    "ValueNode",
    "VisualCardProgram",
    "blocks_to_psct",
    "compile_program_to_lua",
    "parse_lua_to_program",
    "program_from_dict",
    "program_to_dict",
    "psct_to_blocks",
    "sync_three_way",
    "tokenize_lua",
    "validate_lua_syntax",
    "validate_program",
    "verify_card_in_engine",
]
