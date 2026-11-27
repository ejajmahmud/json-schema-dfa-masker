"""CLI for JSON Schema DFA Masker."""
import argparse
import json
from .core import JsonSchemaMasker


def main():
    parser = argparse.ArgumentParser(description="JSON Schema DFA Masker CLI")
    parser.add_argument("--schema", required=True, help="JSON schema string")
    parser.add_argument("--prefix", required=True, help="Partial JSON prefix")
    parser.add_argument("--candidates", nargs="+", default=['"', "{", "}", "1", "true", "null"], help="Candidate tokens")
    args = parser.parse_args()

    masker = JsonSchemaMasker(json.loads(args.schema))
    print(json.dumps({
        "prefix_valid": masker.accepts_prefix(args.prefix),
        "is_complete": masker.is_complete(args.prefix),
        "allowed_candidates": masker.mask_candidates(args.prefix, args.candidates),
    }, indent=2))


if __name__ == "__main__":
    main()
