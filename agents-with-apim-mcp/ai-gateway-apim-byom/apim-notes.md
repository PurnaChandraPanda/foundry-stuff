

In order to enforce the 429 on first request, the `estimate-prompt-tokens` need to be true. If its false otherwise, then prompts could be passed to backend though limit is exceeded in policy level.

The policy to follow in APIM level in such case, is like following.

```xml
<policies>
    <inbound>
        <base />
        <set-backend-service id="apim-generated-policy" backend-id="foundry3-ai-endpoint" />
        <llm-token-limit tokens-per-minute="1000" counter-key="@(context.Subscription.Id)" 
                        estimate-prompt-tokens="true" 
                        remaining-tokens-header-name="x-ratelimit-remaining-tokens" />
    </inbound>
    <backend>
        <base />
    </backend>
    <outbound>
        <base />
        <set-header name="x-apim-request-id" exists-action="override">
            <value>@(context.RequestId.ToString())</value>
        </set-header>
    </outbound>
    <on-error>
        <base />
        <set-header name="x-apim-request-id" exists-action="override">
            <value>@(context.RequestId.ToString())</value>
        </set-header>
    </on-error>
</policies>
```

With this policy, user will get 429 in right place at any time, i.e. when prompt token size limit is crossed at policy TPM limit level.

## References
[APIM/llm-token-limit-policy/attributes](https://learn.microsoft.com/en-us/azure/api-management/llm-token-limit-policy#attributes)
[APIM/llm-token-limit-policy](https://learn.microsoft.com/en-us/azure/api-management/llm-token-limit-policy#considerations-for-token-counts-and-estimation)
