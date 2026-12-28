# Install on Railway

Railway is a cloud platform that allows you to instantly deploy and scale applications.
They have over 200 templates that can easily be deployed, and Baserow is one of them.

## Create an account

If you don't have an account already, you can navigate to https://railway.app/, and
create a new account.

## Start new project

After that you can click on the button `Start a New Project`, search for `Baserow`,
click on it, and you will immediately see the preconfigured settings. Click on the
`Deploy` button, and wait until all the services spin up.

## Encryption key

Baserow doesn't start without `BASEROW_ENCRYPTION_KEY`. If the Baserow service has no
such variable, add one with the output of `openssl rand -base64 32`, and back it up apart
from the database, see
[encryption keys](https://baserow.io/docs/installation%2Fencryption-keys).

## Launch

When the containers started, you can click on the Baserow one, and then click on the
`***.railway.app` link to open Baserow.

## Not compatible with Trial plan

Baserow is unfortunately not compatible with the trial plan. It has a maximum of 512 MB
of memory, and even running Baserow with environment variable `BASEROW_RUN_MINIMAL=True`
it's not enough to run the all-in-one image. You have to be on the Hobby plan at
minimal.
