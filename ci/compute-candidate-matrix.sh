#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Prints the images a release's packages build in. CANDIDATE_IMAGE_VERSIONS lists them as JSON,
# [{"CUDA_VER": ..., "LINUX_VER": ..., "PYTHON_VER": ...}, ...]; the caller takes them from the build rows in
# shared-workflows' matrix.yaml.
set -euo pipefail

: "${RAPIDS_VERSION_MAJOR_MINOR:?Frozen train container version is required}"
if [[ ! "${RAPIDS_VERSION_MAJOR_MINOR}" =~ ^[0-9]{2}\.[0-9]{2}$ ]]; then
  echo 'Invalid frozen container version' >&2
  exit 1
fi
: "${CANDIDATE_IMAGE_VERSIONS:?The images that packages build in are required}"
export BUILD_TYPE=branch
export RAPIDS_VERSION_MAJOR_MINOR
yq -o json matrix.yaml | jq -c --argjson versions "${CANDIDATE_IMAGE_VERSIONS}" '
  include "ci/compute-matrix";
  compute_candidate_matrix(.; $versions)
'
