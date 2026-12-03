# Shared helpers for the offline scripts (sourced, not run).

# The image of a top-level service in a compose file (two-space indent), not a depends_on entry of the same name.
#   image_of docker-compose.yml llm   ->   ollama/ollama:0.5.7
# For "image: ${MONICOMM_LLM_IMAGE:-ollama/ollama:0.5.7}" it prints the default, the image the bundle carries.
image_of() {
  awk -v svc="$2" '$0 == "  " svc ":" {found=1} found && $1 == "image:" {print $2; exit}' "$1" \
    | sed -E 's/^\$\{[A-Z0-9_]+:-([^$}]+)\}$/\1/'
}
