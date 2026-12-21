load("@rules_img//img:layer.bzl", "layer_from_binary")
load(":fixture.bzl", "describer", "probe")
load(":weights.bzl", "weighted_diamond_test")

weighted_diamond_test(name = "weighted_diamond_test")

describer(name = "description")

probe(name = "probe")

layer_from_binary(
    name = "bundle",
    binary = ":probe",
    path = "/bin/probe",
    runfiles_path = "/app.runfiles",
    runfiles_sharing_mode = "private",
    use_runfiles_groups = True,
)
