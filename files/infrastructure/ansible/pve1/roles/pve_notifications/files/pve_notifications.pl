# Compare the Discord webhook target and default-matcher with the desired
# settings, then create or update them through the API module pvesh itself uses.
# The webhook URL is the secret. It is read here, from the file the nut role
# installs, so it never goes through Ansible.
#
# stdin:  {"apply": bool, "hostname": "..."}
# stdout: {"action": "none|create|update", "before": {}, "after": {}, "others": []}
# The URL is never printed; a difference appears as "(current)" -> "(new)".
use strict;
use warnings;

use JSON;
use MIME::Base64 qw(encode_base64);
use PVE::API2::Cluster::Notifications;
use PVE::Cluster;
use PVE::INotify;
use PVE::Notify;
use PVE::RPCEnvironment;

my $api = 'PVE::API2::Cluster::Notifications';
my $endpoint_name = 'discord';
my $matcher_name = 'default-matcher';
my $boundary = 'homelab-pve-notification';
my $webhook_file = '/etc/nut/discord-webhook';
my $comment = 'Managed by Ansible (homelab pve_notifications)';

# API errors can quote the parameters or the private config, which hold the URL.
# Drop their text and anything written to stderr, and name only the failed step.
sub quietly {
    my ($step, $code) = @_;
    open(my $stderr, '>&', \*STDERR) or die "cannot duplicate stderr\n";
    open(STDERR, '>', '/dev/null') or die "cannot silence stderr\n";
    my $result;
    my $ok = eval {
        local $SIG{__WARN__} = sub { };
        $result = $code->();
        1;
    };
    open(STDERR, '>&', $stderr) or die "cannot restore stderr\n";
    die "Failed to $step. The error text is withheld because it may hold the webhook URL.\n" if !$ok;
    return $result;
}

my $request = from_json(do { local $/; <STDIN> });

open(my $fh, '<', $webhook_file) or die "cannot read $webhook_file\n";
my $url = do { local $/; <$fh> } // '';
close($fh);
$url =~ s/\A\s+|\s+\z//g;
# PVE requires a literal scheme and host in the endpoint's url. The path, which
# holds the webhook's token, is the secret.
my ($host, $path) = $url =~ m{\Ahttps://([A-Za-z0-9.-]+)/([!-~]+)\z}
    or die "$webhook_file does not hold a single https URL with a host and a path\n";

# The {{ }} below are PVE's Handlebars templates, filled in for each notification.
# Discord limits content to 2000 characters, so the message goes in a file.
my $body = join(
    "\r\n",
    "--$boundary",
    'Content-Disposition: form-data; name="payload_json"',
    'Content-Type: application/json',
    '',
    '{"content":"' . $request->{hostname}
        . ' [{{ severity }}] {{ escape title }}","allowed_mentions":{"parse":[]}}',
    "--$boundary",
    'Content-Disposition: form-data; name="files[0]"; filename="message.txt"',
    'Content-Type: text/plain; charset=utf-8',
    '',
    '{{ message }}',
    "--$boundary--",
) . "\r\n";

my $secret = 'name=path,value=' . encode_base64($path, '');
my %want_endpoint = (
    method => 'post',
    url => "https://$host/{{ secrets.path }}",
    header => ['name=Content-Type,value=' . encode_base64("multipart/form-data; boundary=$boundary", '')],
    body => encode_base64($body, ''),
    comment => $comment,
);
my %want_matcher = (
    target => [$endpoint_name],
    'match-severity' => ['notice,warning,error,unknown'],
    comment => $comment,
);

# Lists are compared as sets, and so are the severities within one entry.
# Severities split over several entries differ: in mode "all" they never match.
sub normalize {
    my ($option, $value) = @_;
    return $value if !ref($value);
    my @items = @$value;
    @items = map { join(',', sort split(/\s*,\s*/, $_)) } @items if $option eq 'match-severity';
    my %unique = map { $_ => 1 } @items;
    return join("\n", sort keys %unique);
}

sub differences {
    my ($current, $want) = @_;
    my %changed;
    for my $option (keys %$want) {
        my $value = $current->{$option};
        $changed{$option} = $want->{$option}
            if !defined($value)
            || normalize($option, $value) ne normalize($option, $want->{$option});
    }
    return %changed;
}

# The API returns only secret names, so compare the stored line itself.
sub secret_is_current {
    my $raw = PVE::Cluster::cfs_read_file('priv/notifications.cfg') // '';
    my ($inside, @secrets);
    for my $line (split(/\n/, $raw)) {
        if ($line =~ /\A\S/) {
            $inside = $line =~ /\Awebhook:\s+\Q$endpoint_name\E\s*\z/;
        } elsif ($inside && $line =~ /\A\s+secret\s+(.*?)\s*\z/) {
            push @secrets, $1;
        }
    }
    return @secrets == 1 && $secrets[0] eq $secret;
}

quietly('initialize the PVE environment', sub {
    PVE::INotify::inotify_init();
    my $rpcenv = PVE::RPCEnvironment->init('cli');
    $rpcenv->init_request();
    $rpcenv->set_user('root@pam');
    PVE::Cluster::cfs_update();
});

my (%before, %after);

my $exists = quietly('list the webhook endpoints', sub {
    return scalar grep { $_->{name} eq $endpoint_name } @{ $api->get_webhook_endpoints({}) };
});
my ($endpoint, %endpoint_changed, @endpoint_delete);
if ($exists) {
    $endpoint = quietly('read the webhook endpoint', sub {
        return $api->get_webhook_endpoint({ name => $endpoint_name });
    });
    %endpoint_changed = differences($endpoint, \%want_endpoint);
    @endpoint_delete = ('disable') if $endpoint->{disable};
    if (!quietly('read the stored webhook secret', \&secret_is_current)) {
        $endpoint_changed{secret} = [$secret];
    }
} else {
    $endpoint = {};
    %endpoint_changed = (%want_endpoint, secret => [$secret]);
}

for my $option (keys %endpoint_changed) {
    if ($option eq 'secret') {
        $before{endpoint}{$option} = '(current)' if $exists;
        $after{endpoint}{$option} = '(new)';
    } else {
        $before{endpoint}{$option} = $endpoint->{$option} if defined($endpoint->{$option});
        $after{endpoint}{$option} = $endpoint_changed{$option};
    }
}
for my $option (@endpoint_delete) {
    $before{endpoint}{$option} = $endpoint->{$option};
    $after{endpoint}{$option} = '(unset)';
}

# The endpoint goes first, so a matcher never points at a missing target.
if ($request->{apply}) {
    if (!$exists) {
        quietly('create the webhook endpoint', sub {
            $api->create_webhook_endpoint({ name => $endpoint_name, %endpoint_changed });
        });
    } elsif (%endpoint_changed || @endpoint_delete) {
        quietly('update the webhook endpoint', sub {
            $api->update_webhook_endpoint({
                name => $endpoint_name,
                digest => $endpoint->{digest},
                %endpoint_changed,
                @endpoint_delete ? (delete => \@endpoint_delete) : (),
            });
        });
    }
}

# Read after the endpoint is written, because that changes the digest.
my $matcher = quietly('read the default matcher', sub {
    return $api->get_matcher({ name => $matcher_name });
});
my %matcher_changed = differences($matcher, \%want_matcher);

# Anything else that narrows, inverts or disables the match is removed.
my @matcher_delete = grep {
    my $value = $matcher->{$_};
    !defined($value) ? 0
        : ref($value) eq 'ARRAY' ? @$value > 0
        : $_ eq 'mode' ? $value ne 'all'
        : $_ eq 'expression' ? 1
        : $value ? 1 : 0;
} qw(match-field match-calendar mode invert-match disable expression);

for my $option (keys %matcher_changed) {
    $before{matcher}{$option} = $matcher->{$option} if defined($matcher->{$option});
    $after{matcher}{$option} = $matcher_changed{$option};
}
for my $option (@matcher_delete) {
    $before{matcher}{$option} = $matcher->{$option};
    $after{matcher}{$option} = '(unset)';
}

if ($request->{apply} && (%matcher_changed || @matcher_delete)) {
    quietly('update the default matcher', sub {
        $api->update_matcher({
            name => $matcher_name,
            digest => $matcher->{digest},
            %matcher_changed,
            @matcher_delete ? (delete => \@matcher_delete) : (),
        });
    });
}

# Report, but leave alone, other enabled entries that somebody added.
my $others = quietly('list the other targets and matchers', sub {
    my @found;
    for my $target (@{ $api->get_all_targets({}) }) {
        push @found, "target $target->{name}"
            if $target->{name} ne $endpoint_name
            && ($target->{origin} // '') eq 'user-created' && !$target->{disable};
    }
    for my $other (@{ $api->get_matchers({}) }) {
        push @found, "matcher $other->{name}"
            if $other->{name} ne $matcher_name
            && ($other->{origin} // '') eq 'user-created' && !$other->{disable};
    }
    return [sort @found];
});

my $action =
      !$exists             ? 'create'
    : (%before || %after)  ? 'update'
    :                        'none';

print to_json(
    { action => $action, before => \%before, after => \%after, others => $others },
    { canonical => 1 },
), "\n";
