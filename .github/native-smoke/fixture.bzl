"""A small executable with one empty and two populated groups."""

load("@rules_runfiles_group//runfiles_group:describe.bzl", "describe")

_Payload = provider(fields = ["file"])

def _impl(ctx):
    exe = ctx.actions.declare_file(ctx.label.name)
    payload = ctx.actions.declare_file("payload.txt")
    ctx.actions.write(exe, "#!/bin/sh\nexit 0\n", is_executable = True)
    ctx.actions.write(payload, "frozen payload\n")
    return [
        DefaultInfo(executable = exe, runfiles = ctx.runfiles(files = [exe, payload])),
        _Payload(file = payload),
    ]

def _describe(target, ctx):
    return describe.node(
        add = [
            describe.entry(name = "native#empty", content = depset(), rank = -2),
            describe.entry(name = "native#data", content = depset([target[_Payload].file]), rank = -1),
            describe.entry(name = ctx.label, content = depset([target[DefaultInfo].files_to_run.executable])),
        ],
        executable_group = ctx.label,
    )

describer = describe.make_describer_rule(describe = _describe)

probe = rule(
    implementation = _impl,
    executable = True,
    attrs = {
        "_aspect_rule_hints": attr.label_list(default = [":description"]),
        "_runfiles_group_attrs": attr.string_list(default = []),
    },
)
