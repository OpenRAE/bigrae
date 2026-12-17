"""NGFW device lifecycle, polling, state, and Terraform adaptation.

Callers import each name from its defining module. The package initializer
imports nothing, so a module that imports ``ngfw.native_identity`` does not also
load the NGFW lifecycle modules.
"""
