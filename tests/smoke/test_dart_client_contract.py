"""Contrato do cliente Dart gerado em studio/projects_api_client."""

from __future__ import annotations

import ast
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
CLIENT = ROOT / "studio" / "projects_api_client"
APP = ROOT / "servidor" / "api-internal" / "app"
OPENAPI_PATH = ROOT / "docs" / "api" / "openapi.json"
HTTP_METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})
PART_DIRECTIVE_RE = re.compile(r"^part '([^']+)';$", re.MULTILINE)
WITH_HTTP_INFO_METHOD_RE = re.compile(
    r"Future<Response>\s+(\w+)WithHttpInfo\([^)]*\)\s+async\s*\{(.*?)\n  \}",
    re.DOTALL,
)
PATH_LITERAL_RE = re.compile(r"final path = r'([^']+)'")
INVOKE_METHOD_RE = re.compile(r"apiClient\.invokeAPI\(\s*path,\s*'([A-Z]+)'", re.DOTALL)


def _read_api_version() -> str:
    tree = ast.parse((APP / "version.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "API_VERSION":
                    value = ast.literal_eval(node.value)
                    if isinstance(value, str):
                        return value
    raise AssertionError("API_VERSION not found in servidor/api-internal/app/version.py")


def _to_snake_case(name: str) -> str:
    converted = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    converted = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", converted)
    return converted.replace("-", "_").lower()


def _to_camel_case(identifier: str) -> str:
    parts = [part for part in re.split(r"[_-]+", identifier) if part]
    if not parts:
        raise ValueError(f"Empty operationId: {identifier!r}")
    return parts[0] + "".join(part[:1].upper() + part[1:] for part in parts[1:])


def _is_empty_closed_object_schema(schema: dict[str, object]) -> bool:
    return (
        schema.get("type") == "object"
        and not schema.get("properties")
        and schema.get("additionalProperties") is False
    )


def _collect_operations(spec: dict[str, object]) -> list[tuple[str, str, str, str]]:
    operations: list[tuple[str, str, str, str]] = []
    paths = spec.get("paths")
    assert isinstance(paths, dict)
    for path, item in sorted(paths.items()):
        if not isinstance(item, dict):
            continue
        for method, operation in sorted(item.items()):
            if method.lower() not in HTTP_METHODS or not isinstance(operation, dict):
                continue
            tags = operation.get("tags") or []
            if not tags:
                raise AssertionError(f"Untagged OpenAPI operation: {method.upper()} {path}")
            operation_id = operation.get("operationId")
            if not isinstance(operation_id, str) or not operation_id:
                raise AssertionError(f"Missing operationId: {method.upper()} {path}")
            for tag in tags:
                operations.append((tag, method.upper(), path, operation_id))
    return operations


class DartClientContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.spec = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))
        cls.operations = _collect_operations(cls.spec)
        cls.api_version = _read_api_version()

    def test_package_version_matches_the_api_version(self) -> None:
        pubspec = (CLIENT / "pubspec.yaml").read_text(encoding="utf-8")
        self.assertIn(f"version: '{self.api_version}'", pubspec)

    def test_api_files_match_every_openapi_tag(self) -> None:
        expected = {f"{_to_snake_case(tag)}_api.dart" for tag, _, _, _ in self.operations}
        self.assertTrue(expected)
        actual = {path.name for path in (CLIENT / "lib" / "api").glob("*.dart")}
        self.assertEqual(actual, expected)

    def test_api_methods_cover_every_openapi_operation(self) -> None:
        self.assertTrue(self.operations)
        expected_by_file: dict[str, dict[str, tuple[str, str, str]]] = {}
        for tag, method, path, operation_id in self.operations:
            filename = f"{_to_snake_case(tag)}_api.dart"
            dart_name = _to_camel_case(operation_id)
            expected_by_file.setdefault(filename, {})[dart_name] = (method, path, operation_id)

        for filename, expected_ops in sorted(expected_by_file.items()):
            api_path = CLIENT / "lib" / "api" / filename
            text = api_path.read_text(encoding="utf-8")
            generated_ops: dict[str, tuple[str, str]] = {}
            for match in WITH_HTTP_INFO_METHOD_RE.finditer(text):
                name, body = match.group(1), match.group(2)
                path_match = PATH_LITERAL_RE.search(body)
                method_match = INVOKE_METHOD_RE.search(body)
                with self.subTest(api=filename, method=name):
                    self.assertIsNotNone(path_match)
                    self.assertIsNotNone(method_match)
                    assert path_match is not None and method_match is not None
                    generated_ops[name] = (method_match.group(1), path_match.group(1))
                    self.assertIn(f" {name}(", text)

            self.assertEqual(set(generated_ops), set(expected_ops), filename)
            for dart_name, (expected_method, expected_path, operation_id) in sorted(
                expected_ops.items()
            ):
                with self.subTest(api=filename, operation_id=operation_id):
                    self.assertEqual(
                        generated_ops[dart_name],
                        (expected_method, expected_path),
                    )

    def test_models_cover_every_openapi_component_schema(self) -> None:
        schemas = self.spec.get("components", {}).get("schemas", {})
        self.assertTrue(schemas)
        models_dir = CLIENT / "lib" / "model"
        for schema_name, schema in sorted(schemas.items()):
            if _is_empty_closed_object_schema(schema):
                continue
            model_file = models_dir / f"{_to_snake_case(schema_name)}.dart"
            with self.subTest(schema=schema_name):
                self.assertTrue(model_file.is_file(), model_file.name)
                text = model_file.read_text(encoding="utf-8")
                self.assertRegex(
                    text,
                    re.compile(rf"^class {re.escape(schema_name)}\b", re.MULTILINE),
                    f"{model_file.name} missing class {schema_name}",
                )

    def test_library_exports_all_generated_apis_and_models(self) -> None:
        lib_dir = CLIENT / "lib"
        exported = set(PART_DIRECTIVE_RE.findall((lib_dir / "api.dart").read_text(encoding="utf-8")))
        api_parts = {f"api/{path.name}" for path in (lib_dir / "api").glob("*.dart")}
        model_parts = {f"model/{path.name}" for path in (lib_dir / "model").glob("*.dart")}
        self.assertTrue(api_parts)
        self.assertTrue(model_parts)
        self.assertTrue(api_parts.issubset(exported), sorted(api_parts - exported))
        self.assertTrue(model_parts.issubset(exported), sorted(model_parts - exported))
        for part in sorted(exported):
            with self.subTest(part=part):
                self.assertTrue((lib_dir / part).is_file(), part)

    def test_regeneration_is_scripted(self) -> None:
        script = (ROOT / "tools" / "generate_dart_client.sh").read_text(encoding="utf-8")
        self.assertIn("export_openapi.py", script)
        self.assertIn("openapi-generator-cli", script)
        self.assertIn("patch_dart_client.py", script)
        self.assertIn("dart analyze", script)
        self.assertIn("version.py", script)
        self.assertIn("pubVersion=${API_VERSION}", script)


if __name__ == "__main__":
    unittest.main()
