import datetime
import platform
import shutil
from pathlib import Path

from invoke import task

@task
def check_dynamic_versioning(c):
    result = c.run("poetry self show plugins", hide=True, warn=True)
    if "poetry-dynamic-versioning" not in result.stdout:
        print(
            "poetry-dynamic-versioning plugin not found, installing it "
            "(required for poetry install/build to pick up the git-derived version)..."
        )
        c.run("poetry self add poetry-dynamic-versioning[plugin]")


@task(pre=[check_dynamic_versioning])
def develop(c):
    c.run("poetry install")
    c.run("poetry run pre-commit install")

@task(pre=[check_dynamic_versioning])
def develop_full(c):
    c.run("poetry install")
    c.run("poetry run pre-commit install")
    c.run("cd ../WorldBuilder && invoke develop")

#: The tests' output files (see tests/conftest.py, output_dir)
TEST_OUTPUT_PATH = Path("target") / "tests"


def _clean_test_output():
    """Empty target/tests before a full run, so it holds this run's files only."""
    shutil.rmtree(TEST_OUTPUT_PATH, ignore_errors=True)


@task
def test(c):
    _clean_test_output()
    c.run("poetry run pytest tests/ -n auto")


@task()
def install(c):
    c.run("poetry install --without dev,test")


@task
def quality(c):
    c.run("poetry run pre-commit run --all-files")


@task
def check_env(c):
    c.run("pip freeze |grep numpy ; pip freeze |grep scipy ; pip freeze |grep space_flight")


@task
def deploy(c):
    c.run("poetry publish --build --repository space_flight")


@task
def coverage(c):
    _clean_test_output()
    c.run(
        "poetry run pytest tests -v -n auto --cov-report term --cov-report html:htmlcov --cov-report xml --cov=./src/"
    )
    c.run("poetry run coverage report")
    c.run("poetry run coverage xml")


# @task
# def deploydirty(c):
#     c.run("rm -rf dist/*")
#     c.run("python setup.py clean")
#     date = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
#     c.run(f"python setup.py egg_info -b{date} sdist bdist_wheel")
#     targz_to_move = next(Path("./dist").glob("*.tar.gz"))

#     is_on_windows = "Windows" in platform.system()

#     if is_on_windows:
#         dirty_packages_dir = str(
#             Path("//SRV-DATA01/Commun/99_ECHANGE/Digital/dirty_packages")
#         )
#     else:
#         dirty_packages_dir = str(
#             Path("/media/Commun/99_ECHANGE/Digital/dirty_packages")
#         )
#     print(f"Moving {targz_to_move} to {dirty_packages_dir}/{targz_to_move.name}")
#     shutil.move(str(targz_to_move), dirty_packages_dir)

@task
def doc(c, path=r"./docs/build"):
    c.run("poetry install --with docs")
    c.run(f'poetry run sphinx-build -M html docs/source "{path}/latest"')
    print(f"Doc written in {path}/latest")
    c.run(f'poetry run sphinx-build -M html docs/source "{path}/$(poetry version -s)"')
    print(f"Doc written in {path}/$(poetry version -s)")

@task
def profile(
    c, steps=900, warmup_steps=200, timing_steps=900, output="profiles/dev_level.prof"
):
    c.run(
        "poetry run python scripts/profile_dev_level.py "
        f"--steps {steps} --warmup-steps {warmup_steps} "
        f"--timing-steps {timing_steps} --output {output}"
    )
    print(f"Profile written to {output}")
    print(f"View it with: poetry run snakeviz {output}")


@task
def clean(c):
    shutil.rmtree("build", ignore_errors=True)
    shutil.rmtree("dist", ignore_errors=True)
    shutil.rmtree("iframe_figures", ignore_errors=True)
    shutil.rmtree("target", ignore_errors=True)