{ nixpkgs-fast, llm-agents }:
final: prev:
let
  fastPkgs = import nixpkgs-fast {
    system = prev.stdenv.hostPlatform.system;
    overlays = [ llm-agents.overlays.shared-nixpkgs ];
  };
in
{
  fast = {
    inherit (fastPkgs)
      bun
      uv
      devenv
      jujutsu
      jjui
      ;
    inherit (fastPkgs.llm-agents)
      claude-code
      pi
      antigravity-cli
      copilot-cli
      gemini-cli
      ;
  };
}
