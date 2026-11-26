# Facility and spoken location data

## Facility registry

CareLine loads its runtime directory from `FACILITY_REGISTRY_PATH`, which
defaults to `facility_registry.json` in this directory. The bundled file has
22 demo records around Ojota and Ogba, Lagos. Use
`facility_registry.example.json` to see the shape of a registry entry.

The registry combines two kinds of data. Public directory fields identify the
facility and its location. The clinical and coordination fields tell CareLine
which capabilities it may match and how it can check availability. The
`source` field describes where the public directory fields came from. Review
timestamps describe review metadata in the registry. Google Places listing
data alone cannot establish a clinical service or whether staff can receive
a specific caller.

The bundled records use `operation_mode: "demo"`,
`availability_channel: "local_simulation"`, and
`capability_source: "simulated"`. Their configured care services, emergency
availability, and referral eligibility are fixtures for rehearsing the workflow.
A verified demo listing can be returned by the matcher when the other rules
allow it. Pending and suspended entries are kept in the file for review and
excluded from runtime offers.

The bundled records have no facility dial numbers. To rehearse a SIP
consultation, set `FACILITY_CONTACT_PHONE_OVERRIDE` to a handset you control.
For a real directory, each facility needs its reviewed details and intended
contact number. Production validates that the test override is unset.

## Spoken places

`spoken_places.json` gives the static routing provider coordinates for area
names a caller can say over the phone. The loader trims and lowercases the
names, and the static lookup resolves an exact name. Static routing then
estimates travel from straight-line distance. Select the lookup file with
`SPOKEN_PLACES_PATH`.

To extend local coverage, add the facilities to the registry and add the
spoken names to the lookup file. Google routing uses the area's spoken name
and landmark in its Places request and uses Routes for the road estimates.
The registry still decides which facilities are eligible to be offered.
