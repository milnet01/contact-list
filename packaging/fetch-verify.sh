# shellcheck shell=bash
# Sourced by build-linux.sh and wine-setup.sh -- not run on its own.

# Download <url> to <dest> if missing, then verify the sha256 on EVERY run, so a
# truncated cached file from a killed run is caught, not reused. A mismatch
# deletes the file and fails, so the next run downloads a fresh copy (CL-0110).
fetch_verify() {  # fetch_verify <url> <dest> <sha256>
  local url="$1" dest="$2" sha="$3"
  # -m is a hard timeout; no -s, so a slow download shows its progress.
  [ -f "$dest" ] || curl -fL --retry 3 -m 300 "$url" -o "$dest"
  if ! echo "${sha}  ${dest}" | sha256sum -c -; then
    rm -f "$dest"
    echo "Checksum mismatch: deleted ${dest}. Run again to download a fresh copy." >&2
    return 1
  fi
}
