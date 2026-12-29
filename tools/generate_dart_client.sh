#!/usr/bin/env bash
set -Eeuo pipefail

JAR="${1:-${OPENAPI_GENERATOR_JAR:-}}"
if [[ "${1:-}" == "--jar" ]]; then
  JAR="${2:?informe o caminho do jar}"
fi
if [[ -z "$JAR" ]]; then
  echo "defina OPENAPI_GENERATOR_JAR ou passe --jar <caminho>" >&2
  echo "download: https://repo1.maven.org/maven2/org/openapitools/openapi-generator-cli/7.12.0/openapi-generator-cli-7.12.0.jar" >&2
  exit 2
fi

python3 tools/export_openapi.py
python3 tools/generate_identity_models.py
API_VERSION="$(python3 -c 'import ast, pathlib; tree = ast.parse(pathlib.Path("servidor/api-internal/app/version.py").read_text(encoding="utf-8")); print(next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "API_VERSION" for t in n.targets)))')"
SPEC30="$(mktemp --suffix=.json)"
trap 'rm -f "$SPEC30"' EXIT
python3 tools/openapi_to_30.py docs/api/openapi.json "$SPEC30"
rm -rf studio/projects_api_client/lib studio/projects_api_client/doc
java -jar "$JAR" generate -g dart -i "$SPEC30" -o studio/projects_api_client \
  --additional-properties="pubName=projects_api_client,pubVersion=${API_VERSION},pubDescription=Generated client for the supabase-multitenant Projects API. DO NOT EDIT BY HAND.,hideGenerationTimestamp=true,dateLibrary=core" --skip-validate-spec
rm -f studio/projects_api_client/git_push.sh studio/projects_api_client/.travis.yml
python3 tools/patch_dart_client.py
dart pub get --directory=studio/projects_api_client
dart analyze studio/projects_api_client/lib
