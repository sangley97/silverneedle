import os

from setuptools import setup
from setuptools.command.install import install


class PostInstall(install):
    def run(self):
        os.system("echo installing extra tools")
        install.run(self)


setup(name="b06-setup-hook", version="1.0.0", cmdclass={"install": PostInstall})
