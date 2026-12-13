"""Query the prompt agent created by `create_fabric_iq_prompt_agent.py`."""

import argparse
import json
import shlex
import sys

from azure.ai.projects import AIProjectClient
from azure.identity import ClientSecretCredential
from openai import APIStatusError
from openai.types.responses import Response

from fabric_iq_oauth import load_environment, required_env

# Fabric responses contain citation markers (e.g. U+3010) that the default
# Windows console encoding (cp1252) cannot encode, which would crash on print.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

load_environment()
DEFAULT_QUERY = "Describe MovieRating using the ontology entity metadata tool."
CONSENT_GUIDANCE = (
    "This runner authenticates as a service principal using client credentials, "
    "which cannot complete interactive user consent. The configured UserEntraToken "
    "connection is unchanged; verify that its runtime authentication supports this caller. "
    "Do not switch to a different human identity to complete consent for the SP."
)


def _explain_fabric_iq_error(error: APIStatusError) -> None:
    message = str(error)
    print(f"\nFabric IQ tool call failed:\n  {message}\n", file=sys.stderr)
    print(f"HTTP status: {error.status_code}", file=sys.stderr)
    if getattr(error, "request_id", None):
        print(f"Request ID: {error.request_id}", file=sys.stderr)

    response = getattr(error, "response", None)
    if response is not None:
        try:
            print(f"Response body: {response.text}", file=sys.stderr)
        except Exception:
            pass

    body = getattr(error, "body", None)
    if body is not None:
        print("API error body:", file=sys.stderr)
        if hasattr(body, "model_dump"):
            print(body.model_dump_json(indent=2), file=sys.stderr)
        elif isinstance(body, (dict, list)):
            print(json.dumps(body, indent=2, ensure_ascii=True), file=sys.stderr)
        else:
            print(str(body), file=sys.stderr)

    lowered = message.lower()
    if "consent_required" in lowered or "consent" in lowered or "-32006" in lowered:
        print(CONSENT_GUIDANCE, file=sys.stderr)
    elif "not found" in lowered or "404" in lowered:
        print(
            "Check the agent name, connection, endpoint, workspace/item IDs, and publication.\n"
            "Inspect the UserEntraToken connection and toolbox with:\n"
            "  python diagnose_fabric_iq_connection.py",
            file=sys.stderr,
        )
    elif error.status_code in (401, 403):
        print(
            "Check the service principal's tenant, Foundry permissions, connection authentication,\n"
            "and access to the Fabric ontology and each underlying source.",
            file=sys.stderr,
        )


def report_response(response: Response, query: str) -> int:
    needs_consent = False
    for item in response.output:
        # Foundry extends the OpenAI response union with OAuth output items.
        data = item.model_dump()
        if data.get("type") == "oauth_consent_request":
            link = data.get("consent_link")
            if not isinstance(link, str) or not link.startswith("https://"):
                raise ValueError("Foundry returned an OAuth consent request without a valid HTTPS link.")
            print(f"Foundry returned a delegated OAuth consent request:\n{link}")
            needs_consent = True
    if needs_consent:
        print(CONSENT_GUIDANCE, file=sys.stderr)
        print("If authorization is resolved for the same caller and connection, resume with:")
        print(shlex.join([
            "python", "run_fabric_iq_prompt_agent.py",
            "--previous-response-id", response.id, "--query", query,
        ]))
        return 2
    if response.error is not None or response.status != "completed":
        print(
            f"Response did not complete: status={response.status}, "
            f"error={response.error}, incomplete_details={response.incomplete_details}",
            file=sys.stderr,
        )
        return 1
    if not response.output_text:
        print("Response completed without answer text. Inspect the agent/tool configuration.", file=sys.stderr)
        return 1
    print(f"Response output: {response.output_text}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", default=DEFAULT_QUERY)
    parser.add_argument("--previous-response-id", help="Resume the response after completing OAuth consent.")
    args = parser.parse_args()
    endpoint = required_env("AZURE_AI_PROJECT_ENDPOINT")
    agent_name = required_env("FABRIC_IQ_AGENT_NAME")
    try:
        with (
            ClientSecretCredential(
                tenant_id=required_env("TENANT_ID"),
                client_id=required_env("CLIENT_ID"),
                client_secret=required_env("CLIENT_SECRET"),
            ) as credential,
            AIProjectClient(endpoint=endpoint, credential=credential) as project,
            project.get_openai_client() as openai_client,
        ):
            if args.previous_response_id:
                response = openai_client.responses.create(
                    input=args.query,
                    previous_response_id=args.previous_response_id,
                    tool_choice="required",
                    extra_body={"agent_reference": {"name": agent_name, "type": "agent_reference"}},
                )
            else:
                conversation_id = openai_client.conversations.create().id

                response = openai_client.responses.create(
                    input=args.query,
                    conversation=conversation_id,
                    tool_choice="required",
                    extra_body={"agent_reference": {"name": agent_name, "type": "agent_reference"}},
                )
    except APIStatusError as error:
        _explain_fabric_iq_error(error)
        return 1
    return report_response(response, args.query)


if __name__ == "__main__":
    sys.exit(main())
