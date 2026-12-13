# Campaign Allocation Agent

## Overview
Python-based campaign allocation solution for the HackerRank Orchestrate challenge.

## Requirements
- Python 3.10 or later
- No third-party Python packages required.
- Uses Python standard library modules.

## Project Structure
- code/main.py: Loads campaign requests and SQLite datasets.
- code/engine.py: Campaign decision and evaluation logic.
- code/processor.py: Historical delivery evidence and capacity processing.
- code/generate_output.py: Generates campaign output CSV.

## Dataset
Keep the supplied dataset folder beside the code folder at the project root.
The dataset is not included in this code archive.

## Run
From the project root, execute:

    python code/generate_output.py

The generator writes submission.csv in the project root.
It processes the 500 marketing requests.

## Output Validation
The final generated output was checked for:
- 500 rows
- 500 unique case IDs
- 39 creative recommendations
- 92 A/B comparisons
- Valid JSON in JSON output columns

## Evaluation Notes
The solution includes evidence processing and decision logic.
A separate full evaluator report was not generated. No evaluator score or verdicts are claimed here.

## Reproducibility
The supplied dataset files must be present in the root-level dataset folder.
