# Failure-log redaction for the stack smoke (#988, #2877).
# Gunicorn request lines and IdP logs can carry the OIDC authorization code,
# state, nonce, tokens, session key, and client secret. Each value ends at
# whitespace, '&', ';', or a double quote. test_redaction.py tests this filter.
s/(code|state|nonce|access_token|id_token|sessionid|client_secret)=[^[:space:]&;"]*/\1=REDACTED/g
