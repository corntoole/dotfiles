# Temporary escape hatch for tools Nix cannot currently supply, sourced from
# Homebrew or mise with a mandatory expiration date and exit criteria.
#
# Example entry:
#   escapeHatch.entries = [
#     {
#       name = "example-tool";
#       manager = "brew";
#       reason = "Not yet packaged in nixpkgs";
#       added = "2026-12-01";
#       expires = "2027-02-01";
#       exit = "Package available in nixpkgs-unstable";
#     }
#   ];

{ config, lib, pkgs, ... }:

let
  cfg = config.escapeHatch;

  isLeapYear = y:
    (y - (y / 4) * 4 == 0)
    && ((y - (y / 100) * 100 != 0) || (y - (y / 400) * 400 == 0));

  daysInMonth = y: m:
    if builtins.elem m [ 1 3 5 7 8 10 12 ] then 31
    else if builtins.elem m [ 4 6 9 11 ] then 30
    else if m == 2 then (if isLeapYear y then 29 else 28)
    else 0;

  parseDate = s:
    let
      m = builtins.match "([0-9]{4})-([0-9]{2})-([0-9]{2})" s;
    in
    if m == null then null
    else
      let
        year = lib.toIntBase10 (builtins.elemAt m 0);
        month = lib.toIntBase10 (builtins.elemAt m 1);
        day = lib.toIntBase10 (builtins.elemAt m 2);
      in
      if year >= 1 && month >= 1 && month <= 12 && day >= 1 && day <= daysInMonth year month then
        { inherit year month day; }
      else
        null;

  # Howard Hinnant's days_from_civil algorithm (for year >= 1).
  daysFromCivil = { year, month, day }:
    let
      y = year - (if month <= 2 then 1 else 0);
      era = y / 400;
      yoe = y - era * 400;
      doy = (153 * (month + (if month > 2 then -3 else 9)) + 2) / 5 + day - 1;
      doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    in
    era * 146097 + doe - 719468;

  dateType = lib.types.mkOptionType {
    name = "date-YYYY-MM-DD";
    description = "real calendar date in YYYY-MM-DD format";
    check = v: builtins.isString v && parseDate v != null;
    merge = lib.mergeEqualOption;
  };

  nonEmptyStr = lib.types.addCheck lib.types.str (s: s != "") // {
    name = "nonEmptyStr";
    description = "non-empty string";
  };

  entrySubmodule = lib.types.submodule {
    options = {
      name = lib.mkOption {
        type = nonEmptyStr;
        description = "Tool name as known by the package manager.";
      };
      manager = lib.mkOption {
        type = lib.types.enum [ "brew" "mise" ];
        description = "Package manager supplying the tool.";
      };
      reason = lib.mkOption {
        type = nonEmptyStr;
        description = "Why Nix cannot supply this tool right now.";
      };
      added = lib.mkOption {
        type = dateType;
        description = "Date the entry was added (YYYY-MM-DD).";
      };
      expires = lib.mkOption {
        type = dateType;
        description = "Expiration date (YYYY-MM-DD), at most 90 days after added.";
      };
      exit = lib.mkOption {
        type = nonEmptyStr;
        description = "What must be true to move the tool to Nix.";
      };
      version = lib.mkOption {
        type = lib.types.str;
        default = "latest";
        description = "Tool version (used by mise; brew entries must be \"latest\").";
      };
    };
  };

  brewEntries = builtins.filter (e: e.manager == "brew") cfg.entries;
  miseEntries = builtins.filter (e: e.manager == "mise") cfg.entries;

  # Formulae that stay without an expiration date: the names in homebrew.brews
  # that do not come from an entry here.
  permanentBrews = lib.subtractLists (map (e: e.name) brewEntries)
    (map (b: b.name) config.homebrew.brews);

  entryAssertions = entry:
    let
      label = "${entry.manager} '${entry.name}'";
      addedParsed = parseDate entry.added;
      expiresParsed = parseDate entry.expires;
      datesValid = addedParsed != null && expiresParsed != null;
      daysDiff =
        if datesValid then
          (daysFromCivil expiresParsed) - (daysFromCivil addedParsed)
        else
          0;
      sameKeyCount = builtins.length (
        builtins.filter (e: e.manager == entry.manager && e.name == entry.name) cfg.entries
      );
    in
    [
      {
        assertion = datesValid;
        message = "escapeHatch.entries (${label}): added (${entry.added}) and expires (${entry.expires}) must be valid YYYY-MM-DD calendar dates";
      }
      {
        assertion = !datesValid || daysDiff > 0;
        message = "escapeHatch.entries (${label}): expires (${entry.expires}) must be after added (${entry.added})";
      }
      {
        assertion = !datesValid || daysDiff <= 90;
        message = "escapeHatch.entries (${label}): expires (${entry.expires}) must be at most 90 days after added (${entry.added})";
      }
      {
        assertion = sameKeyCount == 1;
        message = "escapeHatch.entries (${label}): duplicate entry for ${entry.manager} '${entry.name}'";
      }
      {
        assertion = entry.manager != "brew" || entry.version == "latest";
        message = "escapeHatch.entries (${label}): brew entry must have version \"latest\" (got \"${entry.version}\")";
      }
    ];

  serializeEntry = e: {
    inherit (e) name manager reason added expires exit version;
  };
in
{
  options.escapeHatch.entries = lib.mkOption {
    type = lib.types.listOf entrySubmodule;
    default = [ ];
    description = "Temporary Homebrew or mise tool entries with expiration dates.";
  };

  config = {
    assertions = lib.concatMap entryAssertions cfg.entries;

    homebrew.brews = map (e: e.name) brewEntries;

    environment.etc = lib.mkMerge [
      {
        "escape-hatch.json".text = builtins.toJSON {
          entries = map serializeEntry cfg.entries;
          inherit permanentBrews;
        };
      }
      (lib.mkIf (miseEntries != [ ]) {
        "mise/conf.d/escape-hatch.toml".text =
          "[tools]\n"
          + lib.concatMapStringsSep "\n" (e: "${builtins.toJSON e.name} = ${builtins.toJSON e.version}") miseEntries
          + "\n";
      })
    ];

    environment.systemPackages = [
      (pkgs.runCommand "escape-hatch-check" { } ''
        install -Dm555 ${../../bin/escape-hatch-check} $out/bin/escape-hatch-check
      '')
    ];
  };
}
