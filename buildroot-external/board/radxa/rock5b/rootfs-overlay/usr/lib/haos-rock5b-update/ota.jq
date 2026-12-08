def version_key:
  capture("^(?<major>0|[1-9][0-9]*)\\.(?<minor>0|[1-9][0-9]*)(?:\\.(?<patch>0|[1-9][0-9]*))?(?:\\.(?<revision>0|[1-9][0-9]*))?(?<dev>\\.dev[0-9]+)?$")
  | [(.major | tonumber), (.minor | tonumber), ((.patch // "0") | tonumber),
     ((.revision // "0") | tonumber), (if .dev then 0 else 1 end)]
  | if all(.[0:4][]; . <= 65535) then . else error("Version section exceeds 65535") end;

def release_version:
  .tag_name | capture("^rock5b-(?<upstream>(?:0|[1-9][0-9]*)\\.(?:0|[1-9][0-9]*)(?:\\.(?:0|[1-9][0-9]*))?)-r(?<revision>[1-9][0-9]*)$")
  | . + {version: ((.upstream | split(".") | if length == 2 then . + ["0"] else . end) + [.revision] | join("."))};

def candidates($current; $requested):
  ($current | version_key) as $installed
  | [ .[] | select(.draft == false and .prerelease == false)
      | . as $release
      | (try release_version catch null) as $v | select($v != null)
      | (try ($v.version | version_key) catch null) as $key | select($key != null)
      | select($key[0] == $installed[0] and $key > $installed)
      | select($requested == "" or $v.version == $requested)
      | ["haos_rock5b-\($v.version).img.xz", "haos_rock5b-\($v.version).raucb",
         "SHA256SUMS.rock5b", "build-info.txt", "rock5b-ota.json"] as $names
      | select(all($names[]; . as $name | any($release.assets[]?;
          .name == $name and .state == "uploaded" and .size > 0)))
      | {tag: .tag_name, upstream: $v.upstream, revision: ($v.revision | tonumber),
         version: $v.version, key: $key,
         size: ([.assets[] | select(.name == "haos_rock5b-\($v.version).raucb")][0].size)} ]
  | sort_by(.key) | reverse;

def valid_index($release):
  . as $index
  | .schema == 1 and .channel == "stable" and .board == "rock5b" and .compatible == "haos-rock5b"
    and .version == $release.version and .upstream_ref == $release.upstream
    and .revision == $release.revision and .release_tag == $release.tag
    and .source_major == $release.key[0]
    and (.minimum_version | type == "string" and test("^[0-9]+\\.[0-9]+(?:\\.[0-9]+)?(?:\\.[0-9]+)?$"))
    and ((.minimum_version | version_key) <= $release.key)
    and .bundle.name == "haos_rock5b-\($release.version).raucb"
    and (.bundle.size | type == "number" and . > 0 and . <= 4294967296 and . == floor)
    and .bundle.size == $release.size
    and (.bundle.sha256 | type == "string" and test("^[0-9a-f]{64}$"));

def boot_ready:
  . as $status
  | .compatible == "haos-rock5b"
    and (.boot_primary | type == "string")
    and any(.slots[] | to_entries[];
      .key == $status.boot_primary and (.key == "kernel.0" or .key == "kernel.1")
      and .value.class == "kernel" and .value.state == "booted" and .value.boot_status == "good");
