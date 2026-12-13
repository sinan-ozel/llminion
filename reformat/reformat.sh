#!/bin/bash
set -e

echo ""
echo "=========================================="
echo "Running Black (code formatter)..."
echo "=========================================="
black server/ tests/

echo ""
echo "=========================================="
echo "Running docformatter (docstring formatter)..."
echo "=========================================="
# docformatter exits 3 when it changed files; that is success here.
docformatter server/ tests/ || [ $? -eq 3 ]

echo ""
echo "=========================================="
echo "Running isort (import sorter)..."
echo "=========================================="
isort server/ tests/

echo ""
echo "=========================================="
echo "Formatting complete!"
echo "=========================================="
