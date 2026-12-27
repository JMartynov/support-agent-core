"""A guided demo on a live helpdesk, and the same demo as an unattended acceptance test.

The person works in a fresh Claude Code session of their own, in a prepared folder with the MCP
server and a skill. This program plays everything around it: it writes as the customer, shows what
to say, runs the approvals and removes everything at the end. ``--acceptance`` plays the same scenes
with a real Claude session and lets a second one judge them.

The helpdesk is a :class:`~saf_testkit.guided.desk.Desk` of the connector's repository.
"""
