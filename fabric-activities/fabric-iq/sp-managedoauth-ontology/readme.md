# Fabric ontology through Foundry managed user authentication

Activties are planned for local or prompt agents into Fabric Ontology via Fabric IQ MCP - with Managed UserEntraToken as remote tool auth type. Any authenticated user would start agent on client side. The authentication flow would be like following.

```text
SP user -> local agent -> MCP Tool -> Fabric ontology
SP user -> local agent -> Foundry toolbox -> UserEntraToken (delegated via PMI) -> Fabric ontology
SP user -> Foundry prompt agent -> Fabric IQ tool -> UserEntraToken (delegated via PMI) -> Fabric ontology
```

As a pre-requisite, confirm that the SP user has `Foundry User` role on Foundry account/ project levels. Also, for Fabric IQ Ontology access case, confirm that SP user has at least `contributor` role at Fabric workspace level.

## 1. Configure the local user and environment

Copy [.env.example](.env.example) to `.env` if needed and populate the existing
project/model and Fabric workspace/item IDs. The separate resource names are:

```dotenv
FABRIC_IQ_CONNECTION_NAME="fabric-iq-managed-oauth-ontology"
FABRIC_IQ_TOOLBOX_NAME="fabric-iq-managed-oauth-toolbox"
FABRIC_IQ_AGENT_NAME="MyFabricIQManagedOAuthOntologyAgent"
FABRIC_IQ_SERVER_LABEL="fabriciq-managed-oauth-ontology"
FABRIC_IQ_ITEM_TYPE="ontology"
```

The provisioning caller needs connection write permissions on the project 
(for example, Foundry Project Manager); verification needs connection-read access.
Developers need the appropriate Foundry project roles to publish agents/toolboxes. Runtime users need Foundry
access and access to the Fabric ontology and any data sources they query.
See [OAuth identity passthrough prerequisites](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/mcp-authentication#oauth-identity-passthrough).

## 2. Create the connection with Azure CLI (`az rest`)

No connector identifier is needed. The script provisions a `UserEntraToken`
connection using the Fabric API audience. It uses `AZURE_AI_PROJECT_ID` directly, so connection creation does
not depend on Foundry data-plane discovery, an `azd` project/environment, or an
`azd` sign-in. No Azure Developer CLI extension is required.

```bash
# In Git Bash, export this explicitly before running the script.
export MSYS_NO_PATHCONV=1

# Sign in to TENANT_ID, then create or update the connection.
./create_fabric_iq_connection.sh
```

The PUT URL is:

```text
https://management.azure.com{AZURE_AI_PROJECT_ID}/connections/{FABRIC_IQ_CONNECTION_NAME}?api-version=2025-10-01-preview
```

## 3. Direct-client comparison only

The diagnostic, [diagnose_fabric_iq_connection.py](./diagnose_fabric_iq_connection.py),
uses `ClientSecretCredential` with `TENANT_ID`, `CLIENT_ID` and `CLIENT_SECRET`
from the environment or `.env`. Use the secret **value**, not its identifier.
Keep secrets out of source control and diagnostic output. Missing configuration
stops explicitly; the diagnostic never falls back to `az login`.

Direct probes use the SP's Fabric token. Connection verification uses its ARM
token and requires connection-read access; toolbox probes use its Foundry token
and require Foundry access. The saved `UserEntraToken` connection remains
unchanged: client credentials do not convert delegated user authentication into
app-only forwarding. A successful direct probe does not establish that the
toolbox can forward the SP identity.

The local direct runner, [local_fabriciq_direct_agent.py](./local_fabriciq_direct_agent.py),
also uses `ClientSecretCredential` with the same three required settings. It
uses the SP for both direct Fabric requests and Foundry model inference, with
no Azure CLI identity fallback. Grant that SP the required Foundry model access
and Fabric ontology/backing-source access. Other runners and provisioning
scripts retain their existing authentication behavior.

```bash
# Discover raw names and print a ready-to-copy ALLOWED_TOOLS assignment `in .env`.
python diagnose_fabric_iq_connection.py --tool-source direct

python local_fabriciq_direct_agent.py
```

The diagnostic's `--tool-source direct` mode bypasses the Foundry connection and
requests a Fabric bearer token for the SP, as does the local direct-agent
script. A direct probe does **not test the
Foundry UserEntraToken connection**. `ALLOWED_TOOLS` applies
only to this direct-client comparison, not to the toolbox or prompt agent.


## 4. Publish and invoke a prompt agent

```bash
python create_fabric_iq_prompt_agent.py
python run_fabric_iq_prompt_agent.py --query "What is the sum of Quantity across all shipment records? Distinguish units from shipment count."
```

This path attaches `FabricIQPreviewTool` **directly** to the prompt agent; it does
not use the toolbox. The agent references the same UserEntraToken connection.
`require_approval="never"` disables tool-call approvals, **not OAuth consent**.

The invocation runner uses `ClientSecretCredential` with `TENANT_ID`, `CLIENT_ID`
and `CLIENT_SECRET` for Foundry requests, including resumed responses. It never
falls back to the Azure CLI user. The SP needs Foundry agent-invocation access.
This changes the calling identity, not the published agent definition or the
connection's `UserEntraToken` authentication; app-only forwarding must be
supported separately.

The agent-creation script also uses `ClientSecretCredential` with these same
three settings for connection verification and publishing a new agent version.
The SP needs connection-read permission and Foundry agent-write permission.
There is no Azure CLI identity fallback; existing instructions, model selection
and tool/connection bindings are preserved.

If the service returns `oauth_consent_request` response items, the runner prints their
`consent_link`, and exits with code 2 (authorization is still pending). A
client-credentials SP cannot complete interactive user consent: verify the
connection's supported authentication rather than signing in as a different
human user. If authorization is resolved for the same caller/connection, use
the printed `--previous-response-id` command to resume the same response and
question. Failed/incomplete responses exit with code 1.
Successful answers exit with code 0.


## 5. Publish and test a toolbox

```bash
python create_fabric_iq_toolbox.py
python create_fabric_iq_toolbox.py --list
```

The publisher verifies the UserEntraToken connection before creating a new toolbox version.
It authenticates both connection verification and Foundry toolbox creation/listing
as the SP using `ClientSecretCredential` with `TENANT_ID`, `CLIENT_ID` and
`CLIENT_SECRET`. There is no Azure CLI identity fallback. The SP needs
connection-read permission and the appropriate Foundry toolbox write permission
to publish (read permission to list). This changes the provisioning caller, not
the connection's delegated `UserEntraToken` authentication or runtime forwarding.
It continues to use `FabricIQPreviewToolboxTool`; there is no separate OAuth tool
class and no Fabric token is passed from the local agent.

Use the version printed by the publisher (the examples assume version 1):

```bash
python diagnose_fabric_iq_connection.py --tool-source toolbox --toolbox-version 1
```

The diagnostic defaults to `--tool-source toolbox`, which goes **through Foundry**.
It verifies
that the published version references the configured connection, lists all MCP tool
pages, and optionally calls `list_ontology_entities` without an LLM. Entity names
are exact matches. Tool results and errors are printed rather than summarized by
the model. Metadata success does not prove access to backing-table rows.

Choose the source whose tool names you need:

| Flag | Names returned | Use |
| --- | --- | --- |
| `--tool-source toolbox` | Actual toolbox names, such as `fabriciq-managed-oauth-ontology___list_ontology_entities` | Foundry toolbox calls |
| `--tool-source direct` | Actual Fabric names, such as `list_ontology_entities` | Direct-client `ALLOWED_TOOLS` |

Direct mode queries Fabric itself; it does not merely remove a prefix. It skips
Foundry connection and toolbox checks and ignores `ALLOWED_TOOLS` so a stale
allowlist cannot hide tools. Neither diagnostic mode filters the discovered list.
Do not combine direct mode with `--toolbox-version`, `--connection-only`, or
`--setup`. The toolbox runner does not use the direct client's `ALLOWED_TOOLS`.

```bash
python local_fabriciq_toolbox_agent.py --toolbox-version 1 --query "What is the sum of Quantity across all shipment records? Distinguish units from shipment count."

python local_fabriciq_toolbox_agent.py --toolbox-version 1 --query "Group shipments by destination location and show total shipped units, highest first. Include a grand total."

python local_fabriciq_toolbox_agent.py --toolbox-version 1 --query "List every product with its ProductId, SupplierId and supplier name. Include products even if supplier details are missing."
```

The toolbox runner uses `ClientSecretCredential` with `TENANT_ID`, `CLIENT_ID`
and `CLIENT_SECRET` for version discovery, the Foundry toolbox MCP connection,
and model inference. It does not fall back to the Azure CLI user. The SP needs
the corresponding Foundry permissions. The connection's `UserEntraToken`
configuration is unchanged; authenticating the local runner as an SP does not
establish support for forwarding app-only identity through a delegated connection.
Timeouts, tool-result handling and query arguments are unchanged.

The runner prints the tools available to the model. If the endpoint still exposes
only `list_ontology_entities` and `list_ontology_rules`, changing authentication has not added a
row-query engine. Do not confuse ontology metadata with movie records. 

The toolbox runner enables `include_detailed_errors` on its chat client for
diagnosing failed tool calls. Exception details are returned to the model, not
just printed locally; use this only in a trusted diagnostic session. Set
`client.function_invocation_configuration["include_detailed_errors"]` to `False`
after troubleshooting. This exposes underlying errors but does not fix a failed
ontology query.


## References

- [Fabric IQ integration and authentication](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/fabric-iq)
- [Managed vs custom OAuth and prompt-agent consent](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/mcp-authentication#oauth-identity-passthrough)
- [Toolbox OAuth consent errors](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/model-context-protocol)
- [Ontology MCP server](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-mcp-server)
