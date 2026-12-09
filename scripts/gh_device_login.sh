#!/usr/bin/env bash
# GitHub device-flow login. Prints the one-time user code, then polls.
# The access token is piped straight into gh and never printed.
set -uo pipefail

CLIENT_ID="178c6fc778ccc68e1d6a"
SCOPE="repo,read:org,gist,workflow"
STATE="${1:-/tmp/gh_device_state}"

RESP=$(curl -s --max-time 30 -X POST -H "Accept: application/json" \
  -d "client_id=${CLIENT_ID}&scope=${SCOPE}" \
  https://github.com/login/device/code)

DEVICE_CODE=$(printf '%s' "$RESP" | sed -n 's/.*"device_code":"\([^"]*\)".*/\1/p')
USER_CODE=$(printf '%s' "$RESP" | sed -n 's/.*"user_code":"\([^"]*\)".*/\1/p')
INTERVAL=$(printf '%s' "$RESP" | sed -n 's/.*"interval":\([0-9]*\).*/\1/p')
INTERVAL=${INTERVAL:-5}

if [ -z "$DEVICE_CODE" ] || [ -z "$USER_CODE" ]; then
  echo "FAILED_TO_GET_CODE: $RESP"
  exit 1
fi

mkdir -p "$(dirname "$STATE")"
printf '%s' "$DEVICE_CODE" > "${STATE}.code"
chmod 600 "${STATE}.code"
echo "USER_CODE=${USER_CODE}"
echo "URL=https://github.com/login/device"
echo "WAITING_FOR_APPROVAL..."

DEADLINE=$(( $(date +%s) + 890 ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  sleep "$INTERVAL"
  POLL=$(curl -s --max-time 30 -X POST -H "Accept: application/json" \
    -d "client_id=${CLIENT_ID}&device_code=${DEVICE_CODE}&grant_type=urn:ietf:params:oauth:grant-type:device_code" \
    https://github.com/login/oauth/access_token)

  case "$POLL" in
    *access_token*)
      TOKEN=$(printf '%s' "$POLL" | sed -n 's/.*"access_token":"\([^"]*\)".*/\1/p')
      if printf '%s' "$POLL" | grep -q '"error"'; then
        echo "UNEXPECTED: $POLL"; exit 1
      fi
      # Never echo the token. Pipe it directly into gh; guard the headless
      # keyring hang the skill documents, then fall back to hosts.yml.
      if printf '%s' "$TOKEN" | timeout 25 gh auth login --with-token 2>/dev/null; then
        gh auth setup-git >/dev/null 2>&1
        echo "AUTH_OK via gh"
      else
        LOGIN=$(curl -s --max-time 20 -H "Authorization: token ${TOKEN}" \
          https://api.github.com/user | sed -n 's/.*"login": *"\([^"]*\)".*/\1/p')
        mkdir -p ~/.config/gh
        printf 'github.com:\n    users:\n        %s:\n            oauth_token: %s\n    git_protocol: https\n    oauth_token: %s\n    user: %s\n' \
          "$LOGIN" "$TOKEN" "$TOKEN" "$LOGIN" > ~/.config/gh/hosts.yml
        chmod 600 ~/.config/gh/hosts.yml
        echo "AUTH_OK via hosts.yml (user: ${LOGIN})"
      fi
      rm -f "${STATE}.code"
      echo "LOGIN_COMPLETE"
      exit 0 ;;
    *authorization_pending*) : ;;
    *slow_down*) INTERVAL=$((INTERVAL + 5)) ;;
    *expired_token*) echo "CODE_EXPIRED"; exit 1 ;;
    *access_denied*) echo "USER_DENIED"; exit 1 ;;
    *error*) echo "ERROR: $POLL"; exit 1 ;;
  esac
done
echo "TIMED_OUT"
exit 1
