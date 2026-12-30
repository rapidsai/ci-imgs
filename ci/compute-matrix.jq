# SPDX-FileCopyrightText: Copyright (c) 2023-2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

def compute_arch($x):
  $x + {ARCHES: ["amd64", "arm64"]};

def compute_repo($x):
  if
    env.BUILD_TYPE == "pull-request"
  then
    "staging"
  else
    $x.IMAGE_REPO
  end;

def compute_tag_prefix($x):
  if
    env.BUILD_TYPE == "branch"
  then
    env.RAPIDS_VERSION_MAJOR_MINOR + "-"
  else
    $x.IMAGE_REPO + "-" + env.PR_NUM + "-" + env.RAPIDS_VERSION_MAJOR_MINOR + "-"
  end;

def compute_tag_prefix_no_rapids_version($x):
  if
    env.BUILD_TYPE == "branch"
  then
    ""
  else
    $x.IMAGE_REPO + "-" + env.PR_NUM + "-"
  end;

# Compute image URI in the form '{repo}/{name}:{tag}'
def compute_image_name($x):
  compute_repo($x) as $repo |
  compute_tag_prefix($x) as $tag_prefix |
  "rapidsai/" + $repo + ":" + $tag_prefix + "cuda" + $x.CUDA_VER + "-" + $x.LINUX_VER + "-" + "py" + $x.PYTHON_VER |
  $x + {IMAGE_NAME: .};

# Similar to compute_image_name(), but without RAPIDS version number
def compute_image_name_no_rapids_version($x):
  compute_repo($x) as $repo |
  compute_tag_prefix_no_rapids_version($x) as $tag_prefix |
  "rapidsai/" + $repo + ":" + $tag_prefix + "cuda" + $x.CUDA_VER + "-" + $x.LINUX_VER + "-" + "py" + $x.PYTHON_VER |
  $x + {IMAGE_NAME_NO_RAPIDS_VERSION: .};

# All builds can read the shared main-publication cache.
def compute_cache_image_name($x):
  "rapidsai/" + $x.IMAGE_REPO + ":cuda" + $x.CUDA_VER + "-" + $x.LINUX_VER + "-" + "py" + $x.PYTHON_VER |
  $x + {MAIN_CACHE_IMAGE_NAME: .};

# On main publications, including manual ones, PR_CACHE_IMAGE_NAME is the same
# as MAIN_CACHE_IMAGE_NAME. Other refs use their own staging cache.
def compute_pr_cache_image_name($x):
  if env.BUILD_TYPE == "branch" and env.GITHUB_REF == "refs/heads/main" then
    $x.MAIN_CACHE_IMAGE_NAME
  elif ((env.CACHE_REF_HASH // "") | test("^[0-9a-f]{32}$")) then
    "rapidsai/staging:" + $x.IMAGE_REPO + "-ref-" + env.CACHE_REF_HASH + "-cuda" + $x.CUDA_VER + "-" + $x.LINUX_VER + "-py" + $x.PYTHON_VER
  else
    error("CACHE_REF_HASH must identify the repository and full ref")
  end |
  $x + {PR_CACHE_IMAGE_NAME: .};

# Checks the current entry to see if it matches the given exclude
def matches($entry; $exclude):
  all($exclude | to_entries | .[]; $entry[.key] == .value);

# Checks the current entry to see if it matches any of the excludes.
# If so, produce no output. Otherwise, output the entry.
def filter_excludes($entry; $excludes):
  select(any($excludes[]; matches($entry; .)) | not);

def lists2dict($keys; $values):
  reduce range($keys | length) as $ind ({}; . + {($keys[$ind]): $values[$ind]});

def compute_base_matrix($input):
  ($input.exclude // []) as $excludes |
  $input | del(.exclude) |
  keys_unsorted as $matrix_keys |
  to_entries |
  map(.value) |
  [
    combinations |
    lists2dict($matrix_keys; .) |
    .IMAGE_REPO = .CI_IMAGE_CONFIG.IMAGE_REPO |
    .DOCKERFILE = .CI_IMAGE_CONFIG.dockerfile |
    .DOCKER_TARGET = .CI_IMAGE_CONFIG.docker_target |
    del(.CI_IMAGE_CONFIG) |
    filter_excludes(.; $excludes) |
    compute_arch(.) |
    compute_image_name(.) |
    compute_image_name_no_rapids_version(.) |
    compute_cache_image_name(.)
  ] |
  {include: .};

# Publication cache writes depend on the invoking repository/ref. Keep that
# runtime context out of the shared, source-bound candidate planning contract.
def compute_matrix($input):
  compute_base_matrix($input) |
  .include |= map(compute_pr_cache_image_name(.));

# Single release-candidate contract for both the producer and train planner.
# Test images are independent; only build images gate candidate release builds.
# $versions lists the images the release's packages build in, as
# {CUDA_VER, LINUX_VER, PYTHON_VER}. It comes from the build rows in
# shared-workflows' matrix.yaml, the one place those versions are chosen: do not
# list them here. Each one must be an image matrix.yaml publishes.
def compute_candidate_matrix($input; $versions):
  if ($versions | type) != "array" or ($versions | length) == 0 then
    error("candidate image versions must be a non-empty list")
  elif any($versions[]; type != "object" or keys != ["CUDA_VER", "LINUX_VER", "PYTHON_VER"]
           or any(.[]; type != "string" or . == "")) then
    error("each candidate image version needs exactly CUDA_VER, LINUX_VER and PYTHON_VER")
  else
    [compute_base_matrix($input).include[] | select(.IMAGE_REPO != "citestwheel")] as $published |
    ($versions[] as $version |
     if ([$published[] | select(matches(.; $version)) | .IMAGE_REPO] | unique) != ["ci-conda", "ci-wheel"]
     then error("matrix.yaml does not publish both build images for candidate \($version | tojson)")
     else empty end) ,
    {include: [$published[] |
      . as $variant | select(any($versions[]; matches($variant; .))) |
      .ARCHES[] as $arch | $variant + {ARCH: $arch} | del(.ARCHES)]}
  end;

# The images a candidate image row builds FROM, by build argument, as tags. The release planner calls this at the
# frozen ci-imgs commit and records each tag's digest in the release train (candidate_image_bases); in candidate
# builds ci/compute-build-args.sh takes exactly those digests and checks them against these tags.
def candidate_base_images($versions):
  if (.CUDA_VER | type) != "string" or (.LINUX_VER | type) != "string" then
    error("candidate base images need CUDA_VER and LINUX_VER")
  elif .IMAGE_REPO == "ci-conda" then
    if ($versions.MINIFORGE_VER | type) != "string" or $versions.MINIFORGE_VER == "" then
      error("candidate base images need MINIFORGE_VER in versions.yaml")
    else
      {
        CUDA_BASE_IMAGE: "docker.io/nvidia/cuda:\(.CUDA_VER)-base-\(.LINUX_VER)",
        MINIFORGE_BASE_IMAGE: "docker.io/condaforge/miniforge3:\($versions.MINIFORGE_VER)"
      }
    end
  elif .IMAGE_REPO == "ci-wheel" then
    {BASE_IMAGE: "docker.io/nvidia/cuda:\(.CUDA_VER)-devel-\(.LINUX_VER)"}
  elif .IMAGE_REPO == "citestwheel" then
    {CUDA_BASE_IMAGE: "docker.io/nvidia/cuda:\(.CUDA_VER)-base-\(.LINUX_VER)"}
  else
    error("unsupported IMAGE_REPO for candidate base images: \(.IMAGE_REPO)")
  end;
