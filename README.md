# ci-imgs

This repository includes the following CI images for RAPIDS:

- [`rapidsai/ci-conda`](https://hub.docker.com/r/rapidsai/ci-conda/tags): for building and testing RAPIDS `conda` packages
- [`rapidsai/ci-wheel`](https://hub.docker.com/r/rapidsai/ci-wheel/tags): for building and publishing RAPIDS wheels (including pure-Python and manylinux-compliant wheels)
- [`rapidsai/citestwheel`](https://hub.docker.com/r/rapidsai/citestwheel/tags): for testing wheels

The `ci-wheel` and `citestwheel` images include a standalone `uv` in `/usr/local/bin`,
with its version pinned in `versions.yaml`. Existing Python tooling continues to be
installed using pip; downstream jobs explicitly opt in to uv.

## Tagging Strategy

Images built from the `main` branch in CI are double-published with the following tags:

```text
:{rapids_version}-cuda{cuda_version}-{operating_system}-py{python_version}
:cuda{cuda_version}-{operating_system}-py{python_version}
```

Images built from other branches (including release branches), pull requests, or locally only receive the versioned CUDA/OS/Python tag (with `{rapids_version}-`).

One particular combination is also chosen for `latest` tags like these:

```text
:{rapids_version}-latest
:latest
```

For example, during the 25.10 release the following might all point to the same image:

```text
rapidsai/ci-conda:25.10-cuda13.1.0-ubuntu24.04-py3.13
rapidsai/ci-conda:cuda13.1.0-ubuntu24.04-py3.13
rapidsai/ci-conda:25.10-latest
rapidsai/ci-conda:latest
```

But starting with the 25.12 release...

```text
# these images are unchanged
rapidsai/ci-conda:25.10-cuda13.1.0-ubuntu24.04-py3.13
rapidsai/ci-conda:25.10-latest

# these now point to 25.12
rapidsai/ci-conda:cuda13.1.0-ubuntu24.04-py3.13
rapidsai/ci-conda:latest
```

RAPIDS projects and others tightly coupled to RAPIDS releases should use the images prefixed with `{rapids_version}-`.

Other projects that aren't as tightly coupled to RAPIDS may want to use those without `{rapids_version}-`, to automatically
pull in bug fixes, new features, etc. without needing to manually update tags as frequently as RAPIDS releases.

## `latest` tag

The `latest` image tags are controlled by the values in `latest.yaml`.

Pull request builds publish the selected combination to staging with these tags:

```text
rapidsai/staging:{image_type}-{pr_num}-latest
rapidsai/staging:{image_type}-{pr_num}-{rapids_version}-latest
```

## Building the images locally

To build the images locally, you may use the following snippets.

These scripts require the `gha-tools` project.
If you don't have it installed, you may install it like this:

```shell
git clone https://github.com/rapidsai/gha-tools.git /tmp/gha-tools
export PATH="/tmp/gha-tools/tools:${PATH}"
```

The `ci-conda` and `ci-wheel` images require a GitHub token to download sccache releases.
If you have the `gh` CLI installed and authenticated, you can use `gh auth token` to get your token:

```sh
export LINUX_VER=rockylinux8
export CUDA_VER=13.4.3
export PYTHON_VER=3.14
export ARCH=amd64
export GH_TOKEN=$(gh auth token)

export IMAGE_REPO=ci-conda
docker build $(ci/compute-build-args.sh) --secret id=GH_TOKEN -f ci-conda.Dockerfile -t rapidsai/${IMAGE_REPO}:local context/

export IMAGE_REPO=ci-wheel
./ci/sync-base-env.sh "nvidia/cuda:${CUDA_VER}-devel-${LINUX_VER}" ./ci-wheel.Dockerfile
docker build $(ci/compute-build-args.sh) --secret id=GH_TOKEN -f ci-wheel.Dockerfile -t rapidsai/${IMAGE_REPO}:local context/

export IMAGE_REPO=citestwheel
docker build $(ci/compute-build-args.sh) -f citestwheel.Dockerfile -t rapidsai/${IMAGE_REPO}:local context/
```

## Release Builds

RAPIDS releases build `ci-conda` and `ci-wheel` again, privately, in the workflow `ci-images-build-release.yaml` of
[shared-workflows](https://github.com/rapidsai/shared-workflows). It calls these scripts at this repository's commit:

- `ci/compute-candidate-matrix.sh` prints the images that package builds run in. The caller names them in
  `CANDIDATE_IMAGE_VERSIONS`, taken from the build rows of shared-workflows' `matrix.yaml`, which is the only place to
  change the CUDA versions, Python version or operating system that packages build with. This repository only has to
  publish those images: a version missing from `matrix.yaml` here is an error.
- `ci/compute-build-args.sh` takes base images pinned by digest from `CANDIDATE_BASE_IMAGES` and refuses any other tag
  than the ones this repository would use.
- `ci/stage-candidate-gha-tools.sh` adds the `gha-tools` commit that the release records to the build context.

The images published from here do not change: without those inputs they build from the same tags and install the latest
`gha-tools`.

## Cleaning Up

Every build first writes images to the https://hub.docker.com/r/rapidsai/staging repo on DockerHub,
then pushes them on to the individual repos like `rapidsai/base`, `rapidsai/notebooks`, etc.

A scheduled job regularly deletes old images from that `rapidsai/staging` repo.
See https://github.com/rapidsai/workflows/blob/main/.github/workflows/cleanup_staging.yaml for details.

If you come back to a pull request here after more than a few days and find that jobs are failing with errors
that suggest that some necessary images don't exist, re-run all of CI on that pull request to produce new images.
