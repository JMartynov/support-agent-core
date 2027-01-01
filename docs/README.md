# Documentation

New here? Read [how it works](how-it-works.md), then do the [quick start](quick-start.md).

## I want to …

| I want to | Page |
| --- | --- |
| Know what I need and install it | [Installation](installation.md) |
| See a first result with made-up tickets | [Quick start](quick-start.md) |
| Understand what happens with my data | [How it works](how-it-works.md), [stored data](stored-data.md) |
| Connect Claude or another client | [Connect Claude](mcp-configs/README.md) |
| Discuss a ticket with Claude | [Support chat](support-chat.md) |
| Get from a question to a sent reply | [From a question to a reply](question-to-reply.md) |
| Know what Claude can do | [Tools and skills](tools.md) |
| Change a setting | [All settings](configuration.md) |
| Look up a command | [All commands](cli.md) |
| Solve a problem | [Troubleshooting](troubleshooting.md), [error codes](errors.md) |
| Act in an emergency | [Runbook](runbook.md) |
| Connect another helpdesk | [Adapter plugins](adapter-plugins.md), [interface](adapter-interface.md) |
| Know why it is built this way | [Best practices](best-practices.md), [decisions](adr/README.md) |

## All documents

| Document | What it covers |
| --- | --- |
| **Start** | |
| [installation.md](installation.md) | What you need, for all repositories; install, update, remove |
| [quick-start.md](quick-start.md) | First note with made-up tickets |
| [how-it-works.md](how-it-works.md) | Parts, the way of a ticket, where data is, what protects what |
| **Use** | |
| [support-chat.md](support-chat.md) | Discuss a ticket with Claude |
| [question-to-reply.md](question-to-reply.md) | Find a ticket, prepare a reply, approve it |
| [customer-replies.md](customer-replies.md) | Replies, for the person who approves. Off by default |
| [ticket-changes.md](ticket-changes.md) | Status, priority, group or person after an approval. Off by default |
| [release-a-picture.md](release-a-picture.md) | Release one picture for Claude. Off by default, test tickets only |
| [article-drafts.md](article-drafts.md) | A correction in the chat becomes a draft article. Off by default |
| **Look up** | |
| [tools.md](tools.md) | The tools that Claude gets, and the six skills |
| [configuration.md](configuration.md) | Every setting and environment variable |
| [cli.md](cli.md) | Every command and script |
| [mcp-configs/README.md](mcp-configs/README.md) | Connect clients, and how the functions work in detail |
| **Problems** | |
| [troubleshooting.md](troubleshooting.md) | By what you see |
| [errors.md](errors.md) | By code |
| [runbook.md](runbook.md) | Emergencies, daily check, backup, update |
| [runbook-practice.md](runbook-practice.md) | Sheet to practise the emergencies |
| **Security and privacy** | |
| [threats.md](threats.md) | What can happen, what protects, which test proves it |
| [stored-data.md](stored-data.md) | Every table and file, how long, what a deletion removes |
| [not-proven-yet.md](not-proven-yet.md) | What nobody has tried so far |
| [decoding-stages.md](decoding-stages.md) | Which safety rule reads which form of a text |
| **Develop** | |
| [best-practices.md](best-practices.md) | Twenty practices with code and tests |
| [adr/README.md](adr/README.md) | All decisions |
| [adapter-plugins.md](adapter-plugins.md), [adapter-interface.md](adapter-interface.md) | Write a connector |
| [maintaining.md](maintaining.md) | How to release |
| [CONTRIBUTING](../CONTRIBUTING.md), [SECURITY](../SECURITY.md), [CHANGELOG](../CHANGELOG.md) | Contribute, report a vulnerability, changes |
| Packages | [adapter-sdk](../packages/adapter-sdk/README.md), [storage-sqlite](../packages/storage-sqlite/README.md), [core](../packages/core/README.md), [mcp-server](../packages/mcp-server/README.md), [setup](../packages/setup/README.md), [evals](../packages/evals/README.md), [ticket-sim](../packages/ticket-sim/README.md), [testkit](../packages/testkit/README.md) |

## The other repositories

| Repository | What it is | Documentation | Problems |
| --- | --- | --- | --- |
| [adapter-osticket](https://github.com/JMartynov/adapter-osticket) | Connector for osTicket, with an emulator | [index](https://github.com/JMartynov/adapter-osticket/blob/main/docs/README.md) | [troubleshooting](https://github.com/JMartynov/adapter-osticket/blob/main/docs/troubleshooting.md) |
| [saf-adapter-hs](https://github.com/JMartynov/saf-adapter-hs) | Connector for HubSpot Service Hub, with an emulator | [index](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/README.md) | [troubleshooting](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/troubleshooting.md) |
| [osticket-ai-bridge](https://github.com/JMartynov/osticket-ai-bridge) | The plugin inside osTicket | [index](https://github.com/JMartynov/osticket-ai-bridge/blob/main/docs/README.md) | [troubleshooting](https://github.com/JMartynov/osticket-ai-bridge/blob/main/docs/troubleshooting.md) |
| [support-agent-osticket-template](https://github.com/JMartynov/support-agent-osticket-template) | Your own rules and articles for osTicket, to start from | [index](https://github.com/JMartynov/support-agent-osticket-template/blob/main/docs/README.md) | [troubleshooting](https://github.com/JMartynov/support-agent-osticket-template/blob/main/docs/troubleshooting.md) |
| [support-agent-hubspot-template](https://github.com/JMartynov/support-agent-hubspot-template) | The same for HubSpot | [index](https://github.com/JMartynov/support-agent-hubspot-template/blob/main/docs/README.md) | [troubleshooting](https://github.com/JMartynov/support-agent-hubspot-template/blob/main/docs/troubleshooting.md) |
| [support-agent-osticket-installer](https://github.com/JMartynov/support-agent-osticket-installer) | Connects a test copy of osTicket step by step | [index](https://github.com/JMartynov/support-agent-osticket-installer/blob/main/docs/README.md) | [errors](https://github.com/JMartynov/support-agent-osticket-installer/blob/main/docs/ERRORS.md) |
| [support-agent-hubspot-installer](https://github.com/JMartynov/support-agent-hubspot-installer) | Connects a HubSpot test account step by step | [index](https://github.com/JMartynov/support-agent-hubspot-installer/blob/main/docs/README.md) | [errors](https://github.com/JMartynov/support-agent-hubspot-installer/blob/main/docs/ERRORS.md) |

What each one needs: [all repositories at a glance](installation.md#all-repositories-at-a-glance).
