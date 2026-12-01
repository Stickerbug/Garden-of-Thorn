from setuptools import Extension, setup

setup(
    packages=[],
    ext_modules=[Extension('_gtn_card_copy_native', ['card_state.c'])],
)
