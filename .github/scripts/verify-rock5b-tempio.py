from pathlib import Path
import re
import shlex
import subprocess
import sys


PROXY = "https://proxy.golang.org"
VARIABLES = ("HOST_TEMPIO_TARGET_SOURCE", "HOST_TEMPIO_FINAL_DOWNLOAD_DEPENDENCIES", "HOST_TEMPIO_DL_ENV")


def verify_database(database, goal):
    values = {}
    for variable in VARIABLES:
        matches = re.findall(rf"^{variable}=(.*)$", database, re.M)
        if len(matches) != 1:
            raise ValueError(f"Expected one expanded {variable} from Buildroot printvars")
        values[variable] = matches[0]
    stamp = values["HOST_TEMPIO_TARGET_SOURCE"]
    if not Path(stamp).parent.name.startswith("host-tempio-") or Path(stamp).name != ".stamp_downloaded":
        raise ValueError(f"Unexpected tempio source stamp: {stamp}")
    rules = re.findall(rf"^{re.escape(goal)}:([^\n]*)$", database, re.M)
    if not any(stamp in rule.split() for rule in rules):
        raise ValueError(f"No real Buildroot source rule for {goal}")
    dependencies = values["HOST_TEMPIO_FINAL_DOWNLOAD_DEPENDENCIES"].split()
    stamp_rules = re.findall(rf"^{re.escape(stamp)}:([^\n]*)$", database, re.M)
    if "host-go" not in dependencies or not any("host-go" in rule.split() for rule in stamp_rules):
        raise ValueError("Tempio source stamp lacks the real host-go download dependency")
    environment = shlex.split(values["HOST_TEMPIO_DL_ENV"])
    proxies = [item.split("=", 1)[1] for item in environment if item.startswith("GOPROXY=")]
    if not proxies or proxies[-1] != PROXY:
        raise ValueError(f"Effective tempio download GOPROXY is not {PROXY}: {proxies}")
    return stamp


def verify(tree, output, goal):
    command = ["make", "--no-print-directory", "--print-data-base", "-C", str(tree / "buildroot"),
               f"O={output}", f"BR2_EXTERNAL={tree / 'buildroot-external'}",
               f"HOST_TEMPIO_GO_ENV=GOPROXY={PROXY}", "printvars", f"VARS={' '.join(VARIABLES)}"]
    result = subprocess.run(command, text=True, capture_output=True, check=True)
    stamp = verify_database(result.stdout, goal)
    print(f"Verified real Buildroot rule: {goal} -> {stamp}")
    print(f"Verified host-go download dependency and effective GOPROXY={PROXY}")
    print("Rules only; no dependency download, compilation, or image validation")


if __name__ == "__main__":
    try:
        verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3])
    except subprocess.CalledProcessError as error:
        print(error.stderr[-4000:], file=sys.stderr)
        sys.exit(error.returncode)
    except (OSError, ValueError) as error:
        print(f"::error::{error}", file=sys.stderr)
        sys.exit(1)
